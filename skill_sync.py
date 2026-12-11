"""Refresh opt-in personal skill copies from the local Claude sync library."""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import io
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import skill_audit as audit


CODEX_POLICY = "agents/openai.yaml"


class RefreshConflict(ValueError):
    pass


@dataclass
class ConflictReview:
    name: str
    baseline: dict
    local: dict
    incoming: dict
    conflicts: list[str]


def change_lines(path: str, baseline, version, label: str) -> list[str]:
    def describe(entry):
        return "absent" if entry is None else "%d bytes, mode %04o" % (len(entry[0]), entry[1])

    result = ["%s  (%s → %s)" % (label, describe(baseline), describe(version))]
    try:
        texts = [entry[0].decode("utf-8") if entry is not None else "" for entry in (baseline, version)]
        if any("\0" in text for text in texts):
            raise UnicodeError
        changes = list(difflib.unified_diff(*[text.splitlines() for text in texts],
                                            fromfile="previous sync/" + path, tofile=label + "/" + path,
                                            lineterm=""))
        return result + (changes or ["No line changes."])
    except UnicodeError:
        return result + ["Binary content."]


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
    raise RefreshConflict("upstream and personal changes overlap in %s; personal bundle kept" % path)


def require_shelf(root: Path) -> None:
    audit.bundle_files(root)
    text = (root / CODEX_POLICY).read_text(encoding="utf-8")
    parsed, _, _ = audit.parse_frontmatter("---\n" + text + "\n---\n", nested_policy=True)
    policy = (parsed or {}).get("policy")
    if not isinstance(policy, dict) or audit.bool_value(policy.get("allow_implicit_invocation")) is not False:
        raise ValueError("personal copy needs an explicit-only Codex policy")


def preview(home: Path, name: str) -> ConflictReview:
    audit.checked_name(name)
    marker = home / ".skill-sync" / (name + ".zip")
    with audit.library_lock(home) as personal:
        if marker.is_symlink() or marker.parent.is_symlink():
            raise ValueError("unexpected link in sync history")
        installed = personal / name
        require_shelf(installed)
        baseline = decode(marker.read_bytes())
        local, incoming = snapshot(installed), snapshot(upstream(home, name))
        conflicts = []
        with tempfile.TemporaryDirectory(prefix="skill-review-") as directory:
            for path in sorted(set(baseline) | set(incoming)):
                if baseline.get(path) != incoming.get(path):
                    try:
                        merged_file(path, baseline.get(path), local.get(path), incoming.get(path), Path(directory))
                    except RefreshConflict:
                        conflicts.append(path)
        return ConflictReview(name, baseline, local, incoming, conflicts)


def refresh_one(home: Path, marker: Path, name: str, *,
                review: ConflictReview | None = None, choices: dict | None = None) -> bool:
    with audit.library_lock(home) as personal:
        installed = personal / name
        require_shelf(installed)
        if marker.is_symlink() or marker.parent.is_symlink():
            raise ValueError("unexpected link in sync history")
        previous = marker.read_bytes()
        baseline = decode(previous)
        incoming = snapshot(upstream(home, name))
        if incoming == baseline and review is None:
            return False
        local = snapshot(installed)
        if review is not None and (baseline, local, incoming) != (review.baseline, review.local, review.incoming):
            raise ValueError("The skill changed during review. Open the conflict again for the latest versions.")
        backups = audit.managed_root(home, ".skill-backups")
        with tempfile.TemporaryDirectory(prefix=".refresh-", dir=backups) as directory:
            scratch = Path(directory)
            staged = scratch / name
            shutil.copytree(installed, staged, symlinks=True)
            changed = False
            # Delete before adding so a file can become a directory.
            updates = []
            for path in sorted(set(baseline) | set(incoming)):
                if baseline.get(path) == incoming.get(path):
                    continue
                choice = (choices or {}).get(path)
                if choice:
                    value = (local if choice == "personal" else incoming).get(path)
                else:
                    value = merged_file(path, baseline.get(path), local.get(path), incoming.get(path), scratch)
                updates.append((path, value))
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


def resolve(home: Path, review: ConflictReview, choices: dict) -> None:
    if not review.conflicts or set(choices) != set(review.conflicts) or set(choices.values()) - {"personal", "synced"}:
        raise ValueError("Choose a version for each conflict")
    name = audit.checked_name(review.name)
    marker = home / ".skill-sync" / (name + ".zip")
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    refresh_one(home, marker, name, review=review, choices=choices)
    record_status(home, marker, {"started": started, "checked": dt.datetime.now(dt.timezone.utc).isoformat(),
                                 "outcome": "Resolved", "detail": ""}, background=False)


def status(home: Path) -> dict:
    state = home / ".skill-sync"
    if state.is_symlink():
        return {}
    return {marker.stem: read_status(marker.with_suffix(".json")) for marker in sorted(state.glob("*.zip"))}


def read_status(path: Path) -> dict:
    if path.is_symlink() or not path.exists():
        return {}
    try:
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def record_status(home: Path, marker: Path, result: dict, background: bool) -> None:
    with audit.library_lock(home):
        path = marker.with_suffix(".json")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("unexpected link in refresh status path")
        before = path.read_bytes() if path.exists() else None
        record = read_status(path)
        for key in (("latest", "background") if background else ("latest",)):
            previous = record.get(key)
            if not isinstance(previous, dict) or result["started"] >= previous.get("started", ""):
                record[key] = result
        audit.write_settings((path, before, (json.dumps(record, indent=2) + "\n").encode()))


def refresh(home: Path, *, background: bool = False) -> tuple[list[str], list[str]]:
    state = home / ".skill-sync"
    if state.is_symlink():
        return [], ["Unexpected sync history directory link"]
    updated, errors = [], []
    for marker in sorted(state.glob("*.zip")):
        started = dt.datetime.now(dt.timezone.utc).isoformat()
        outcome, detail = "Current", ""
        try:
            name = audit.checked_name(marker.stem)
            if not audit.entry_exists(home / ".skills" / name):
                continue
            if refresh_one(home, marker, name):
                updated.append(name)
                outcome = "Updated"
        except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
            outcome = "Conflict" if isinstance(exc, RefreshConflict) else "Error"
            detail = str(exc)
            errors.append("%s: %s" % (marker.stem, detail))
        try:
            record_status(home, marker, {"started": started,
                                         "checked": dt.datetime.now(dt.timezone.utc).isoformat(),
                                         "outcome": outcome, "detail": detail}, background)
        except (OSError, ValueError) as exc:
            errors.append("%s: could not save refresh status: %s" % (marker.stem, exc))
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
    parser.add_argument("--background", action="store_true", help="record this check as a background run")
    args = parser.parse_args(argv)
    try:
        if args.track:
            track(home, args.track)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    updated, errors = refresh(home, background=args.background)
    print("Refreshed " + ", ".join(updated) if updated else "No shelf updates to apply.")
    for error in errors:
        print(error, file=sys.stderr)
    return 2 if errors else 0
