"""Terminal dashboard for the personal skill-audit library."""
from __future__ import annotations

import argparse
import curses
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import skill_audit as audit
import skill_sync


HOSTS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "gemini": "Gemini CLI",
    "antigravity": "Antigravity app",
    "claude-desktop": "Claude account cache",
}
STATE_LABELS = {"POCKET": "Auto", "SHELF": "Explicit", "DISABLED": "Off", "UNKNOWN": "Unknown"}
STATE_MARKS = {"POCKET": "A", "SHELF": "E", "DISABLED": "X", "UNKNOWN": "?"}


def sync_status_lines(record: dict) -> list[str]:
    lines = []
    for key, label in (("background", "Last background check"), ("latest", "Latest check")):
        check = record.get(key)
        if not isinstance(check, dict):
            lines.append("  %s  Pending" % label)
            continue
        try:
            when = dt.datetime.fromisoformat(check["checked"]).astimezone().strftime("%b %d, %I:%M:%S %p %Z")
        except (KeyError, TypeError, ValueError):
            when = "Unknown time"
        lines.append("  %s  %s  |  %s" % (label, when, check.get("outcome", "Unknown")))
        if check.get("detail"):
            lines.append("    " + str(check["detail"]))
    return lines


def settings_snapshot(home: Path, relative: str) -> tuple[Path, bytes | None]:
    path = home / relative
    if path.is_symlink() or not path.parent.resolve().is_relative_to(home):
        raise ValueError("Unsafe settings path: %s" % path)
    return path, path.read_bytes() if path.exists() else None


def json_control(home: Path, name: str, host: str, action: str) -> None:
    relative = ".claude/settings.json" if host == "claude" else ".gemini/config/skills.json"
    path, before = settings_snapshot(home, relative)
    document = json.loads(before) if before is not None else {}
    if not isinstance(document, dict):
        raise ValueError("Expected a JSON object in %s" % path)
    if host == "claude":
        overrides = document.setdefault("skillOverrides", {})
        if not isinstance(overrides, dict):
            raise ValueError("Expected a skillOverrides object in %s" % path)
        if action == "default":
            if name not in overrides:
                return
            del overrides[name]
        else:
            if overrides.get(name) == action:
                return
            overrides[name] = action
    else:
        exclude = document.get("exclude", [])
        if not isinstance(exclude, list) or not all(isinstance(item, str) for item in exclude):
            raise ValueError("Expected an exclude list in %s" % path)
        if (name in exclude) == (action == "off"):
            return
        document["exclude"] = [item for item in exclude if item != name]
        if action == "off":
            document["exclude"].append(name)
    after = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode()
    audit.write_settings((path, before, after))


def codex_control(home: Path, skill: Path, enabled: bool) -> None:
    if audit.tomllib is None:
        raise ValueError("Editing Codex settings requires Python 3.11 or newer")
    path, before = settings_snapshot(home, ".codex/config.toml")
    text = before.decode() if before is not None else ""
    key = json.dumps(str(skill / "SKILL.md"), ensure_ascii=False)
    marker = "# skill-audit setting for " + skill.name
    block = (
        marker + "\n[[skills.config]]\npath = " + key
        + "\nenabled = " + str(enabled).lower() + "\n"
    )
    # Remove only a previously generated block for this exact file.
    pattern = re.compile(
        r"(?m)^" + re.escape(marker) + r"\r?\n\[\[skills\.config\]\]\r?\npath = "
        + re.escape(key) + r"\r?\nenabled = (?:true|false)\r?\n"
    )
    stripped, count = pattern.subn("", text)
    updated = (stripped.rstrip("\r\n") + "\n\n" if stripped.strip() else "") + block
    if updated == text:
        return
    old, new = audit.tomllib.loads(text), audit.tomllib.loads(updated)
    old_rules = old.get("skills", {}).pop("config", [])
    new_rules = new.get("skills", {}).pop("config", [])
    if not old.get("skills"):
        old.pop("skills", None)
    if not new.get("skills"):
        new.pop("skills", None)
    own_rule = {"path": str(skill / "SKILL.md"), "enabled": enabled}
    # Detections inside TOML multiline strings must leave the file untouched.
    if old != new or len(new_rules) != len(old_rules) - count + 1 or new_rules[-1:] != [own_rule]:
        raise ValueError("Codex settings could not be changed without affecting other entries")
    audit.write_settings((path, before, updated.encode()))


def control_host(home: Path, name: str, host: str, action: str) -> None:
    allowed = ("on", "off", "name-only", "user-invocable-only", "default") if host == "claude" else ("on", "off")
    if action not in allowed:
        raise ValueError("Unsupported host setting: %s" % action)
    with audit.library_lock(home) as root:
        skill = root / audit.checked_name(name)
        audit.bundle_files(skill)
        if host == "codex":
            codex_control(home, skill, action == "on")
        elif host == "gemini":
            audit.write_settings(audit.gemini_update(home, name, action))
        elif host in ("claude", "antigravity"):
            json_control(home, name, host, action)
        else:
            raise ValueError("This interface is managed in its own app")


def local_availability(home: Path, name: str, enabled: bool) -> None:
    """Detach or restore only the links for a single canonical bundle."""
    with audit.library_lock(home) as root:
        skill = root / audit.checked_name(name)
        if skill.is_symlink() or not skill.is_dir():
            raise ValueError("Expected a canonical personal bundle")
        owned, missing, conflicts = audit.discovery_links(home, skill)
        if enabled:
            audit.validate_bundle(skill)
            if conflicts:
                raise ValueError("Existing discovery entry: %s" % conflicts[0])
        changes = []
        try:
            for link in missing if enabled else owned:
                if enabled:
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(skill, target_is_directory=True)
                    changes.append((link, None))
                else:
                    target = link.readlink()
                    link.unlink()
                    changes.append((link, target))
        except BaseException:
            for link, target in reversed(changes):
                if target is None:
                    link.unlink()
                else:
                    link.symlink_to(target, target_is_directory=True)
            raise


DRAFT_DESCRIPTION = "Describe the task this skill handles and when to use it."


def open_draft(home: Path, name: str, new: bool) -> tuple[Path, bytes | None]:
    audit.checked_name(name)
    with audit.library_lock(home) as root:
        installed = root / name
        if new and audit.entry_exists(installed):
            raise ValueError("A personal copy already exists. Select it and press E to edit.")
        if not new:
            audit.bundle_files(installed)
        session = audit.managed_root(home, ".skill-drafts") / name
        source = session / name
        baseline = session / "original"
        draft = source / "SKILL.md"
        if any(path.is_symlink() for path in (session, source, baseline, draft)):
            raise ValueError("Unexpected link in the draft directory")
        if draft.is_file():
            previous = baseline.read_bytes() if baseline.is_file() else None
            if new != (previous is None):
                raise ValueError("This draft already exists with a different install state: %s" % draft)
            return draft, previous
        source.mkdir(parents=True, exist_ok=True)
        if new:
            draft.write_text(
                '---\nname: %s\ndescription: "%s"\n---\n\n# %s\n\n'
                % (name, DRAFT_DESCRIPTION, name.replace("-", " ").title()), encoding="utf-8",
            )
            previous = None
        else:
            previous = (installed / "SKILL.md").read_bytes()
            baseline.write_bytes(previous)
            draft.write_bytes(previous)
        return draft, previous


def install(home: Path, source: Path, *, replace: bool = False,
            baseline: bytes | None = None) -> tuple[str, Path | None]:
    args = argparse.Namespace(command="install", source=str(source), replace=replace, mode=None, gemini=None)
    return audit.manage_bundle(args, home, connect=not replace, baseline=baseline)


def save_draft(home: Path, draft: Path, baseline: bytes | None) -> tuple[str, Path | None]:
    name = audit.checked_name(draft.parent.name)
    expected = home / ".skill-drafts" / name / name / "SKILL.md"
    if draft != expected or draft.resolve() != expected:
        raise ValueError("Expected a draft in the personal draft folder")
    content = draft.read_bytes()
    if baseline == content:
        raise ValueError("The draft matches the original")
    metadata, _, _ = audit.parse_frontmatter(content.decode())
    if baseline is None and (metadata or {}).get("description") == DRAFT_DESCRIPTION:
        raise ValueError("Add a description before installing. The draft is saved at %s" % draft)
    result = install(home, draft, replace=baseline is not None, baseline=baseline)
    # All skill files have been saved in the canonical bundle; this workspace
    # was created only to hold the draft and its comparison baseline.
    shutil.rmtree(draft.parent.parent)
    return result


def retired_skills(home: Path) -> list[Path]:
    backups = home / ".skill-backups"
    if backups.is_symlink() or not backups.is_dir():
        return []
    library = home / ".skills"
    newest = {}
    for bundle in backups.glob("*/*/*/SKILL.md"):
        name = bundle.parent.name
        if name != bundle.parents[2].name or audit.entry_exists(library / name):
            continue
        if not bundle.resolve().is_relative_to(backups):
            continue
        if name not in newest or bundle.parents[1].stat().st_mtime_ns > newest[name].parent.stat().st_mtime_ns:
            newest[name] = bundle.parent
    return sorted(newest.values(), key=lambda candidate: candidate.name)


def findings_for(report: dict, skill: dict) -> list[dict]:
    paths = {skill["real_path"], skill["file"], *skill["reachable_from"]}
    findings = [item for item in report["findings"]
                if item["path"] in paths or (not item["path"] and item["skill"] == skill["name"])]
    return sorted(findings, key=lambda item: ("error", "warning", "notice").index(item["severity"]))


def scope_label(skill: dict, home: Path) -> str:
    if skill["library"] == audit.DESKTOP:
        return "Account cache"
    if Path(skill["real_path"]).parent == home / ".skills":
        return "Personal" if skill["states"] else "Paused / unlinked"
    return "Discovered"


class Dashboard:
    def __init__(self, screen, home: Path, args: argparse.Namespace):
        self.screen = screen
        self.home = home
        self.args = args
        self.query = args.name or ""
        self.index = 0
        self.sort_cost = False
        self.only_issues = False
        self.status = ""
        self.report = {}
        self.rows = []
        self.refresh_shelves()
        self.refresh()

    def refresh_shelves(self) -> bool:
        updated, errors = skill_sync.refresh(self.home)
        if errors:
            self.status = errors[0]
        elif updated:
            self.status = "Refreshed " + ", ".join(updated)
        return bool(updated)

    def refresh(self, select: str = "", *, preserve_selection: bool = True) -> None:
        # Duplicate skill names can represent different personal and account copies.
        previous_path = None
        if preserve_selection and not select and self.rows:
            previous_path = self.rows[self.index][0]["real_path"]
        terms = self.query.casefold().split()
        self.report = audit.build_report(self.args, include_canonical=True)
        self.rows = []
        for skill in self.report["skills"]:
            name = skill["name"].casefold()
            if not all(term in name for term in terms):
                continue
            notes = findings_for(self.report, skill)
            if self.only_issues and not any(item["severity"] != "notice" for item in notes):
                continue
            self.rows.append((skill, notes))
        self.rows.sort(key=lambda row: (-audit.listing_size(row[0]) if self.sort_cost else 0,
                                        row[0]["name"], row[0]["real_path"]))
        self.index = min(self.index, max(0, len(self.rows) - 1))
        if select:
            self.index = next((i for i, (row, _) in enumerate(self.rows) if row["name"] == select),
                              self.index)
        elif previous_path is not None:
            self.index = next((i for i, (row, _) in enumerate(self.rows) if row["real_path"] == previous_path),
                              self.index)

    def line(self, y: int, text: str, attr: int = 0) -> None:
        height, width = self.screen.getmaxyx()
        if 0 <= y < height and width > 1:
            text = "".join(character if character.isprintable() else " " for character in text)
            try:
                self.screen.addnstr(y, 0, text, width - 1, attr)
            except curses.error:
                pass  # A resize can occur between getmaxyx and the draw.

    def draw(self) -> int:
        self.screen.erase()
        height, width = self.screen.getmaxyx()
        header = "Skill Audit | %d skills" % len(self.rows)
        if self.query:
            header += " | Filter " + self.query
        if self.only_issues:
            header += " | Issues"
        self.line(0, header, curses.A_BOLD)
        measured = self.report["budget"]
        totals = "   ".join("%s %s" % (label, format(measured[tool]["total"], ","))
                            for tool, label in (("claude", "Claude"), ("codex", "Codex"), ("gemini", "Gemini")))
        self.line(1, "Listing characters   " + totals)
        name_width = max(12, min(31, width - 38))
        self.line(2, "%-*s  CC CX GM AG CL  %-7s %5s" % (name_width, "Skill", "Health", "Chars"), curses.A_BOLD)
        room = max(1, height - 7)
        start = max(0, self.index - room + 1)
        for index, (skill, notes) in enumerate(self.rows[start:start + room], start):
            health = next((item["severity"].upper() for item in notes if item["severity"] != "notice"), "OK")
            marks = [STATE_MARKS.get(skill["states"].get(host), "-") for host in HOSTS]
            if marks[-1] == "E":
                marks[-1] = "X"  # The account cache flag is an on/off switch.
            summary = "%-*s  %-14s  %-7s %5d" % (name_width, skill["name"][:name_width],
                                               "  ".join(marks), health, audit.listing_size(skill))
            self.line(index - start + 3, summary, curses.A_REVERSE if index == self.index else 0)
        if not self.rows:
            self.line(3, "No matching skills. Press / to change the filter or N to create a skill.")
        self.line(height - 4, self.status or "A Auto   E Explicit   X Off   ? Unknown   – No discovery", curses.A_BOLD)
        self.line(height - 3, "Arrows Select   Enter View   / Filter   B Cost   X Issues   G Audit")
        self.line(height - 2, "N New   D Drafts   I Install   E Edit   H Hosts   P Pause   S Shelf   K Auto")
        self.line(height - 1, "A Archive   U Restore   R Refresh   F Sync status   ? Help   Q Quit")
        self.screen.refresh()
        return room

    def prompt(self, label: str, initial: str = "") -> str | None:
        value = initial
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        try:
            while True:
                height, width = self.screen.getmaxyx()
                self.screen.move(height - 1, 0)
                self.screen.clrtoeol()
                self.line(height - 1, label + value[-max(1, width - len(label) - 2):])
                self.screen.refresh()
                key = self.screen.get_wch()
                if key in ("\n", "\r", curses.KEY_ENTER):
                    return value
                if key == "\x1b":
                    return None
                if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
                    value = value[:-1]
                elif key == "\x15":
                    value = ""
                elif isinstance(key, str) and key.isprintable():
                    value += key
        finally:
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def view(self, title: str, lines: list[str], footer: str = "Arrows Scroll   Esc Back",
             choices: str = "") -> str:
        position = 0
        while True:
            self.screen.erase()
            height, width = self.screen.getmaxyx()
            self.line(0, title, curses.A_BOLD)
            wrapped = [part for line in lines for part in
                       (textwrap.wrap(line.expandtabs(4), max(1, width - 2), replace_whitespace=False) or [""])]
            page = max(1, height - 3)
            position = min(position, max(0, len(wrapped) - page))
            for row, line in enumerate(wrapped[position:position + page], 1):
                self.line(row, line)
            self.line(height - 1, footer, curses.A_BOLD)
            self.screen.refresh()
            key = self.screen.get_wch()
            if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
                position = max(0, position + {curses.KEY_UP: -1, curses.KEY_DOWN: 1,
                                              curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page}[key])
            elif isinstance(key, str):
                normalized = key.lower()
                if normalized in ("\x1b", "q"):
                    return ""
                if normalized in choices:
                    return normalized

    def confirm(self, title: str, lines: list[str]) -> bool:
        return bool(self.view(title, lines, "Enter Confirm   Esc Back", "\n\r"))

    def details(self, skill: dict, notes: list[dict]) -> None:
        lines = [skill["description"], "", scope_label(skill, self.home), skill["file"], "", "Interface discovery"]
        for tool, label in HOSTS.items():
            if tool not in skill["states"]:
                continue
            state = skill["states"][tool]
            chars = len(skill["name"]) + len(skill["listing_descriptions"][tool]) if state == "POCKET" else 0
            label_state = STATE_LABELS[state]
            if tool == audit.DESKTOP:
                label_state = {"POCKET": "Enabled", "SHELF": "Off"}.get(state, label_state)
            lines.append("  %s   %s   %d listing chars" % (label, label_state, chars))
            if tool in skill["host_overrides"]:
                lines.append("    " + skill["host_overrides"][tool])
            lines.extend("    " + path for kind, _, path in skill["occurrences"] if kind == tool)
        if notes:
            lines.extend(["", "Audit findings"])
            lines.extend("  %s  %s" % (note["severity"].upper(), note["message"]) for note in notes)
        tracked = skill_sync.status(self.home)
        if skill["name"] in tracked and Path(skill["real_path"]).parent == self.home / ".skills":
            lines.extend(["", *sync_status_lines(tracked[skill["name"]])])
        text, error = audit.safe_read(Path(skill["file"]))
        lines.extend(["", "SKILL.md", "", *(text.splitlines() if text is not None else [str(error)])])
        self.view(skill["name"], lines)

    def hosts(self, skill: dict) -> None:
        lines = ["Change one interface for " + skill["name"], ""]
        lines.extend("%d  %s   %s" % (index, HOSTS[host], STATE_LABELS.get(skill["states"].get(host), "Unlinked"))
                     for index, host in enumerate(audit.LOCAL_TOOLS, 1))
        lines.extend(["", "Claude account entries can be changed in Claude.",
                      "Claude Code, Gemini, and Antigravity switches match the skill name. Codex matches the file."])
        choice = self.view("Interfaces", lines, "1–4 Select   Esc Back", "1234")
        if not choice:
            return
        host = audit.LOCAL_TOOLS[int(choice) - 1]
        if host == "claude":
            options = {"s": "user-invocable-only", "a": "on", "n": "name-only", "o": "off", "d": "default"}
            labels = ["S Explicit", "A Automatic", "N Name only", "O Off", "D Bundle default"]
        else:
            options = {"e": "on", "o": "off"}
            labels = ["E On", "O Off"]
        action = self.view(HOSTS[host] + " | " + skill["name"], labels, "Choose a letter   Esc Back", "".join(options))
        if action:
            control_host(self.home, skill["name"], host, options[action])
            self.status = "Saved %s setting" % HOSTS[host]
            if host == "antigravity":
                self.status += " | Legacy CLI folders can bypass exclusions"
            self.refresh(skill["name"])

    def edit(self, name: str, new: bool = False) -> None:
        draft, baseline = open_draft(self.home, name, new)
        editor = shlex.split(self.args.editor or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano")
        if not editor:
            raise ValueError("Choose an editor with --editor or VISUAL")
        curses.def_prog_mode()
        curses.endwin()
        try:
            completed = subprocess.run([*editor, str(draft)], check=False)
        finally:
            curses.reset_prog_mode()
            self.screen.clearok(True)
        if completed.returncode:
            raise ValueError("Editor exited with status %d. Draft saved at %s" % (completed.returncode, draft))
        if not self.confirm("Install this draft?" if new else "Apply this edit?",
                            [name, str(draft), "Esc keeps the draft for later."]):
            self.status = "Draft kept at %s" % draft
            return
        name, backup = save_draft(self.home, draft, baseline)
        self.status = "Saved " + name + (" | Backup " + str(backup) if backup else "")
        if new:
            self.query = ""
        self.refresh(name)

    def pick(self, title: str, available: list[Path], action: str) -> Path | None:
        selected = 0
        while True:
            self.screen.erase()
            height, _ = self.screen.getmaxyx()
            room = max(1, height - 3)
            start = max(0, selected - room + 1)
            self.line(0, title, curses.A_BOLD)
            for index, path in enumerate(available[start:start + room], start):
                self.line(index - start + 1, path.name, curses.A_REVERSE if index == selected else 0)
            self.line(height - 1, "Arrows Select   Enter %s   Esc Back" % action, curses.A_BOLD)
            self.screen.refresh()
            key = self.screen.get_wch()
            if key in ("\x1b", "q"):
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                return available[selected]
            if key in (curses.KEY_UP, curses.KEY_DOWN):
                selected = max(0, min(selected + (-1 if key == curses.KEY_UP else 1), len(available) - 1))

    def restore(self) -> None:
        available = retired_skills(self.home)
        if not available:
            self.status = "No archived skills to restore"
            return
        source = self.pick("Archived skills", available, "Restore")
        if source is None:
            return
        name, _ = install(self.home, source)
        self.status = "Restored " + name
        self.query = ""
        self.refresh(name)

    def resolve_conflicts(self) -> None:
        tracked = skill_sync.status(self.home)
        available = [Path(name) for name, record in tracked.items()
                     if isinstance(record.get("latest"), dict) and record["latest"].get("outcome") == "Conflict"]
        if not available:
            self.status = "No refresh conflicts to resolve"
            return
        selected = self.pick("Refresh conflicts", available, "Review")
        if selected is None:
            return
        review = skill_sync.preview(self.home, selected.name)
        if not review.conflicts:
            self.refresh_shelves()
            self.refresh(selected.name)
            self.status = "No overlapping edits for " + selected.name
            return
        choices = {}
        for path in review.conflicts:
            base = review.baseline.get(path)
            personal = skill_sync.change_lines(path, base, review.local.get(path), "Personal")
            synced = skill_sync.change_lines(path, base, review.incoming.get(path), "Synced")
            choice = self.view("Conflict | %s | %s" % (selected.name, path),
                               [path, "", *personal, "", *synced],
                               "Arrows Scroll   P Keep personal   S Keep synced   Esc Cancel", "ps")
            if not choice:
                return
            choices[path] = "personal" if choice == "p" else "synced"
        lines = ["%s  %s" % (version.capitalize(), path) for path, version in choices.items()]
        if self.confirm("Apply these conflict choices?", lines):
            skill_sync.resolve(self.home, review, choices)
            self.status = "Resolved %s | Codex shelf retained" % selected.name
            self.refresh(selected.name)

    def resume_draft(self) -> None:
        root = self.home / ".skill-drafts"
        sessions = [] if root.is_symlink() else sorted(
            path for path in root.glob("*") if not path.is_symlink() and (path / path.name / "SKILL.md").is_file()
        )
        if not sessions:
            self.status = "No saved drafts"
            return
        selected = self.pick("Saved skill drafts", sessions, "Edit")
        if selected:
            self.edit(selected.name, new=not (selected / "original").is_file())

    def run(self) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        while True:
            page = self.draw()
            self.screen.timeout(15000)
            try:
                key = self.screen.get_wch()
            except curses.error:
                if self.refresh_shelves():
                    self.refresh()
                continue
            finally:
                self.screen.timeout(-1)
            if isinstance(key, str):
                key = key.lower()
            if key in ("q", "\x1b"):
                return
            if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
                step = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page}[key]
                self.index = max(0, min(self.index + step, len(self.rows) - 1))
                continue
            try:
                self.action(key)
            except (ValueError, OSError) as exc:
                self.status = str(exc)
                if len(self.status) > self.screen.getmaxyx()[1] - 1:
                    self.view("Action details", [self.status])

    def action(self, key) -> None:
        if key == "/":
            query = self.prompt("Filter: ", self.query)
            if query is not None:
                self.query, self.index = query.strip(), 0
                self.refresh(preserve_selection=False)
        elif key in ("b", "x", "r"):
            self.sort_cost ^= key == "b"
            self.only_issues ^= key == "x"
            if key == "r":
                self.status = ""
                self.refresh_shelves()
            self.refresh()
        elif key == "g":
            findings = ["%s  %s  %s" % (item["severity"].upper(), item["message"],
                                        item["path"] or item["skill"])
                        for item in self.report["findings"] if item["severity"] != "notice"]
            self.view("Library audit", findings or ["No errors or warnings in this scan."])
        elif key == "f":
            tracked = skill_sync.status(self.home)
            lines = [line for name, record in tracked.items() for line in (name, *sync_status_lines(record), "")]
            if self.view("Background shelf refresh", lines or ["No tracked shelves."],
                         "Arrows Scroll   C Review conflicts   Esc Back", "c"):
                self.resolve_conflicts()
        elif key == "?":
            self.view("Skill Audit help", [
                "Columns are Claude Code (CC), Codex (CX), Gemini CLI (GM), Antigravity (AG), and the Claude cache (CL).",
                "/ finds all words in a skill name in any order. Ctrl+U clears the filter prompt.",
                "Enter shows audit findings, paths, and the full skill.",
                "N creates a draft. D resumes saved drafts. E opens the personal skill in VISUAL or EDITOR.",
                "I installs a bundle from a local path. A archives the personal copy. U restores an archive.",
                "H changes one interface. P detaches or restores all local discovery links for the skill.",
                "S and K change explicit or automatic invocation in Claude Code and Codex.",
                "B sorts by listing characters. X filters skills with issues. G shows library-wide findings.",
                "R rescans the files.",
                "Account and other discovered copies can be inspected here. Changes apply to the personal library.",
            ])
        elif key == "n":
            name = self.prompt("New skill name: ")
            if name:
                self.edit(name.strip(), new=True)
        elif key == "d":
            self.resume_draft()
        elif key == "i":
            source = self.prompt("Local skill folder or SKILL.md: ")
            if source:
                path = Path(source.strip()).expanduser()
                name = path.parent.name if path.name == "SKILL.md" else path.name
                replace = audit.entry_exists(self.home / ".skills" / audit.checked_name(name))
                if replace and not self.confirm("Update installed skill?",
                                                [name, "Keep the discovery links and back up the current bundle."]):
                    return
                name, _ = install(self.home, path, replace=replace)
                self.status = "Installed " + name
                self.query = ""
                self.refresh(name)
        elif key == "u":
            self.restore()
        elif self.rows:
            skill, notes = self.rows[self.index]
            name = skill["name"]
            if key in ("\n", "\r", curses.KEY_ENTER, "v"):
                self.details(skill, notes)
            elif key in ("e", "h", "p", "s", "k", "a"):
                if scope_label(skill, self.home) not in ("Personal", "Paused / unlinked"):
                    raise ValueError("Select the canonical personal copy to make changes")
                self.change(key, skill, name)

    def change(self, key: str, skill: dict, name: str) -> None:
        if key == "e":
            self.edit(name)
            return
        if key == "h":
            self.hosts(skill)
            return
        if key == "p":
            enable = not any(tool in audit.LOCAL_TOOLS and scope in ("global", "non-portable")
                             for tool, scope, _ in skill["occurrences"])
            title = "Restore local discovery?" if enable else "Pause local discovery?"
            if not self.confirm(title, [name, "This controls user-level discovery links."]):
                return
            local_availability(self.home, name, enable)
            self.status = ("Resumed " if enable else "Paused ") + name
        elif key == "a":
            if not self.confirm("Archive this skill?", [name, "A recoverable copy goes into ~/.skill-backups."]):
                return
            _, backup = audit.manage_bundle(argparse.Namespace(command="archive", name=name), self.home)
            self.status = "Archived at %s" % backup
        else:
            mode = "shelf" if key == "s" else "pocket"
            audit.manage_bundle(argparse.Namespace(command="mode", name=name, mode=mode, gemini=None), self.home)
            self.status = "Saved %s mode in the bundle" % mode
        self.refresh(name)


def main(argv: list[str], home: Path) -> int:
    parser = argparse.ArgumentParser(prog="skill-audit tui", description="Open the personal skill dashboard.")
    parser.add_argument("name", nargs="*", help="filter skill names by one or more words")
    parser.add_argument("--repo", action="append", default=[], help="include a project inventory")
    parser.add_argument("--editor", help="override VISUAL and EDITOR, for example 'code --wait'")
    args = parser.parse_intermixed_args(argv)
    args.name = " ".join(args.name)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("skill-audit tui needs an interactive terminal. Use skill-audit list for text output.", file=sys.stderr)
        return 2
    args.home, args.tool, args.config = home, None, None
    try:
        curses.wrapper(lambda screen: Dashboard(screen, home, args).run())
    except KeyboardInterrupt:
        return 0
    except (curses.error, OSError, ValueError) as exc:
        print("skill-audit tui: %s" % exc, file=sys.stderr)
        return 3
    return 0
