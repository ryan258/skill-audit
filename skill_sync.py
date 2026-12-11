"""Refresh opt-in personal skill copies from the local Claude sync library."""
from __future__ import annotations

import argparse
import io
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import skill_audit as audit


CODEX_POLICY = "agents/openai.yaml"


def upstream(home: Path, name: str) -> Path:
    root = home / ".claude/skills/synced"
    matches = [path for path in root.glob("*/" + name)
               if (path / "SKILL.md").is_file() and path.resolve() == path]
    if len(matches) != 1:
        raise ValueError("expected one synced copy, found %d" % len(matches))
    return matches[0]


def snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {path.relative_to(root).as_posix(): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
            for path in audit.bundle_files(root) if path.relative_to(root).as_posix() != CODEX_POLICY}


def encode(files: dict) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, (data, mode) in sorted(files.items()):
            item = zipfile.ZipInfo(name)
            item.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
    return output.getvalue()


def decode(content: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != item.filename or item.filename == CODEX_POLICY:
                raise ValueError("unsafe path in sync history")
        return {item.filename: (archive.read(item), stat.S_IMODE(item.external_attr >> 16))
                for item in archive.infolist()}


def merged_file(path: str, base, local, incoming, scratch: Path):
    if local == base:
        return incoming
    if incoming == base or incoming == local:
        return local
    if all(entry is not None for entry in (base, local, incoming)):
        for label, entry in (("local", local), ("base", base), ("incoming", incoming)):
            (scratch / label).write_bytes(entry[0])
        if shutil.which("git"):
            result = subprocess.run(["git", "merge-file", "-p", "local", "base", "incoming"],
                                    cwd=scratch, capture_output=True, timeout=10)
            if result.returncode == 0:
                mode = incoming[1] if local[1] == base[1] else local[1]
                return result.stdout, mode
    raise ValueError("upstream and personal changes overlap in %s; personal bundle kept" % path)


def require_shelf(root: Path) -> None:
    audit.bundle_files(root)
    text = (root / CODEX_POLICY).read_text(encoding="utf-8")
    parsed, _, _ = audit.parse_frontmatter("---\n" + text + "\n---\n", nested_policy=True)
    policy = (parsed or {}).get("policy")
    if not isinstance(policy, dict) or audit.bool_value(policy.get("allow_implicit_invocation")) is not False:
        raise ValueError("personal copy needs an explicit-only Codex policy")


def refresh_one(home: Path, marker: Path, name: str) -> bool:
    with audit.library_lock(home) as personal:
        installed = personal / name
        require_shelf(installed)
        if marker.is_symlink() or marker.parent.is_symlink():
            raise ValueError("unexpected link in sync history")
        previous = marker.read_bytes()
        baseline = decode(previous)
        incoming = snapshot(upstream(home, name))
        if incoming == baseline:
            return False
        local = snapshot(installed)
        backups = audit.managed_root(home, ".skill-backups")
        with tempfile.TemporaryDirectory(prefix=".refresh-", dir=backups) as directory:
            scratch = Path(directory)
            staged = scratch / name
            shutil.copytree(installed, staged, symlinks=True)
            changed = False
            # Delete before adding so a file can become a directory.
            updates = [(path, merged_file(path, baseline.get(path), local.get(path), incoming.get(path), scratch))
                       for path in sorted(set(baseline) | set(incoming)) if baseline.get(path) != incoming.get(path)]
            for path, value in sorted(updates, key=lambda update: update[1] is not None):
                if local.get(path) == value:
                    continue
                target = staged / path
                if value is None:
                    target.unlink()
                    parent = target.parent
                    while parent != staged and not any(parent.iterdir()):
                        parent.rmdir()
                        parent = parent.parent
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(value[0])
                    target.chmod(value[1])
                changed = True
            settings = (marker, previous, encode(incoming))
            if not changed:
                audit.write_settings(settings)
                return False
            audit.validate_bundle(staged)
            require_shelf(staged)
            if snapshot(installed) != local:
                raise ValueError("personal bundle changed during refresh")
            audit.put_bundle(staged, installed, [], audit.backup_path(home, name), settings)
            return True


def refresh(home: Path) -> tuple[list[str], list[str]]:
    state = home / ".skill-sync"
    if state.is_symlink():
        return [], ["Unexpected sync history directory link"]
    updated, errors = [], []
    for marker in sorted(state.glob("*.zip")):
        try:
            name = audit.checked_name(marker.stem)
            if not audit.entry_exists(home / ".skills" / name):
                continue
            if refresh_one(home, marker, name):
                updated.append(name)
        except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
            errors.append("%s: %s" % (marker.stem, exc))
    return updated, errors


def track(home: Path, names: list[str]) -> None:
    with audit.library_lock(home) as personal:
        state = audit.managed_root(home, ".skill-sync")
        for name in names:
            audit.checked_name(name)
            require_shelf(personal / name)
            marker = state / (name + ".zip")
            if not audit.entry_exists(marker):
                audit.write_settings((marker, None, encode(snapshot(upstream(home, name)))))


def main(argv: list[str], home: Path) -> int:
    parser = argparse.ArgumentParser(prog="skill-audit refresh-shelves")
    parser.add_argument("--track", nargs="+", metavar="SKILL", help="follow the synced source for these personal shelves")
    args = parser.parse_args(argv)
    try:
        if args.track:
            track(home, args.track)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    updated, errors = refresh(home)
    print("Refreshed " + ", ".join(updated) if updated else "No shelf updates to apply.")
    for error in errors:
        print(error, file=sys.stderr)
    return 2 if errors else 0
