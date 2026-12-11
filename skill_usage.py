#!/usr/bin/env python3
"""Where skills live and whether they are used. Read-only, offline, no model calls.

  skill-audit where [NAME] [--root PATH] [--by-project]
  skill-audit usage [--days N] [--root PATH] [--by-project] [--logs PATH]

`where` shows which projects carry which skills, as links or as copies.
`usage` counts real skill runs in Claude Code session logs, per project. It also
lists automatic (pocket) skills that never ran. Those cost tokens every session.
This file only reports. It never changes a skill.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

import skill_audit

COMMAND_TAG = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>")


# ---------------------------------------------------------------- where

def digest_of(directory: Path) -> str:
    try:
        return hashlib.sha256((directory / "SKILL.md").read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def project_skills(root: Path) -> List[Dict[str, Any]]:
    """Every project-level skill under root/<project>/, as a link or a copy."""
    records: List[Dict[str, Any]] = []
    try:
        projects = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return records
    for project in projects:
        seen: Set[str] = set()
        for skills_root, _tool, _nested in skill_audit.project_roots(project):
            found, _broken = skill_audit.paths_under(skills_root)
            for directory in found:
                if str(directory) in seen:
                    continue  # .agents/skills is offered for three tools
                seen.add(str(directory))
                records.append({"project": project.name, "skill": directory.name,
                                "path": str(directory),
                                "kind": "link" if directory.is_symlink() else "copy",
                                "digest": digest_of(directory)})
    return records


def where_lines(records: List[Dict[str, Any]], name: Optional[str] = None,
                by_project: bool = False) -> List[str]:
    if name:
        records = [r for r in records if r["skill"] == name]
        if not records:
            return ["No project carries %s." % name]
        versions = {r["digest"] for r in records if r["kind"] == "copy"}
        lines = ["%s is in %d project(s)." % (name, len({r["project"] for r in records}))]
        if len(versions) > 1:
            lines.append("The copies are NOT identical (%d versions)." % len(versions))
        lines += ["  %-30s %-5s %s" % (r["project"], r["kind"], r["path"])
                  for r in sorted(records, key=lambda r: (r["project"], r["path"]))]
        return lines
    if not records:
        return ["No project-level skills found."]
    lines: List[str] = []
    if by_project:
        grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in records:
            grouped[r["project"]].append(r)
        for project in sorted(grouped):
            lines.append("%s  (%d)" % (project, len(grouped[project])))
            lines += ["  %-34s %s" % (r["skill"], r["kind"])
                      for r in sorted(grouped[project], key=lambda r: r["skill"])]
        return lines
    per_skill: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        per_skill[r["skill"]].append(r)
    differ = 0
    lines.append("%-34s %8s %6s %6s" % ("skill", "projects", "links", "copies"))
    for skill, items in sorted(per_skill.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        copies = [r for r in items if r["kind"] == "copy"]
        mark = ""
        if len({r["digest"] for r in copies}) > 1:
            mark, differ = "  copies differ", differ + 1
        lines.append("%-34s %8d %6d %6d%s" % (skill, len({r["project"] for r in items}),
                                             len(items) - len(copies), len(copies), mark))
    lines.append("")
    lines.append("%d skill(s) across %d project(s). %d have copies that differ."
                 % (len(per_skill), len({r["project"] for r in records}), differ))
    return lines


# ---------------------------------------------------------------- usage

def parse_time(text: Any) -> Optional[datetime]:
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content
                        if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def transcript_events(path: Path, known: Optional[Set[str]], seen: Set[str],
                      cutoff: datetime) -> Tuple[Optional[str], List[Tuple[str, Optional[datetime]]]]:
    """(working folder, [(skill, when)]) for one Claude Code transcript.

    Counts the Skill tool, and a typed /name that matches a known skill.
    `seen` holds ids already counted, so a resumed session is not counted twice.
    """
    cwd: Optional[str] = None
    events: List[Tuple[str, Optional[datetime]]] = []
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return None, events
    with handle:
        for raw in handle:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if cwd is None and isinstance(obj.get("cwd"), str):
                cwd = obj["cwd"]
            message = obj.get("message")
            if not isinstance(message, dict):
                continue
            when = parse_time(obj.get("timestamp"))
            if when is not None and when < cutoff:
                continue
            content = message.get("content")
            if isinstance(content, list):
                for block in content:
                    if not (isinstance(block, dict) and block.get("type") == "tool_use"
                            and block.get("name") == "Skill"):
                        continue
                    given = block.get("input") if isinstance(block.get("input"), dict) else {}
                    name = given.get("skill") or given.get("command") or given.get("name")
                    marker = "tool:%s" % (block.get("id") or raw[:80])
                    if isinstance(name, str) and name.strip() and marker not in seen:
                        seen.add(marker)
                        events.append((name.strip().lstrip("/"), when))
            if message.get("role") == "user" or obj.get("type") == "user":
                for match in COMMAND_TAG.finditer(message_text(content)):
                    name = match.group(1)
                    if known is not None and name not in known:
                        continue  # /clear, /help and other built-ins
                    marker = "cmd:%s:%s" % (obj.get("uuid") or raw[:80], name)
                    if marker not in seen:
                        seen.add(marker)
                        events.append((name, when))
    return cwd, events


def project_of(cwd: Optional[str], root: Path) -> str:
    if not cwd:
        return "(unknown)"
    try:
        parts = Path(cwd).resolve(strict=False).relative_to(root).parts
    except ValueError:
        return "(elsewhere)"
    return parts[0] if parts else "(root)"


def known_skill_names(home: Path, records: List[Dict[str, Any]]) -> Set[str]:
    names = {r["skill"] for r in records}
    for library in (home / ".skills", home / ".claude" / "skills"):
        try:
            names.update(p.name for p in library.iterdir() if (p / "SKILL.md").exists())
        except OSError:
            pass
    return names


def collect_usage(logs: Path, root: Path, known: Set[str], days: int,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    result: Dict[str, Any] = {"sessions": 0, "runs": 0, "uses": defaultdict(lambda: defaultdict(int)),
                              "last": {}, "found_logs": logs.is_dir()}
    if not logs.is_dir():
        return result
    seen: Set[str] = set()
    for transcript in sorted(logs.glob("*/*.jsonl")):
        try:
            if datetime.fromtimestamp(transcript.stat().st_mtime, timezone.utc) < cutoff:
                continue
        except OSError:
            continue
        result["sessions"] += 1
        cwd, events = transcript_events(transcript, known, seen, cutoff)
        project = project_of(cwd, root)
        for skill, when in events:
            result["uses"][skill][project] += 1
            result["runs"] += 1
            if when is not None and (skill not in result["last"] or when > result["last"][skill]):
                result["last"][skill] = when
    return result


def idle_pocket_skills(home: Path, used: Set[str]) -> List[Tuple[str, int]]:
    """Claude Code automatic skills with no runs in the window, biggest first.

    A run of `plugin:name` counts as a run of `name`. Two copies of one name
    are listed once, at the larger size.
    """
    ran = set(used) | {name.rsplit(":", 1)[-1] for name in used}
    args = argparse.Namespace(tool=["claude"], repo=[], home=home, config=None,
                              name=None, pocket=False)
    report = skill_audit.build_report(args, inventory_only=True)
    idle: Dict[str, int] = {}
    for skill in report["skills"]:
        if skill["states"].get("claude") != "POCKET" or skill["name"] in ran:
            continue
        idle[skill["name"]] = max(skill_audit.listing_size(skill), idle.get(skill["name"], 0))
    return sorted(idle.items(), key=lambda item: (-item[1], item[0]))


def usage_lines(data: Dict[str, Any], logs: Path, days: int, by_project: bool,
                idle: Optional[List[Tuple[str, int]]], idle_error: Optional[str]) -> List[str]:
    if not data["found_logs"]:
        return ["No Claude Code logs found at %s." % logs,
                "Use --logs PATH if they live somewhere else. Nothing was counted."]
    lines = ["Skill runs in the last %d days (Claude Code logs only)." % days,
             "Scanned %d session file(s). Counted %d skill run(s)." % (data["sessions"], data["runs"]), ""]
    uses = data["uses"]
    if by_project:
        pivot: Dict[str, Dict[str, int]] = defaultdict(dict)
        for skill, projects in uses.items():
            for project, count in projects.items():
                pivot[project][skill] = count
        for project in sorted(pivot):
            lines.append("%s  (%d run(s))" % (project, sum(pivot[project].values())))
            lines += ["  %-34s %4d" % (s, n) for s, n in sorted(pivot[project].items(), key=lambda kv: (-kv[1], kv[0]))]
    elif uses:
        lines.append("%-34s %5s %8s  %s" % ("skill", "runs", "projects", "last run"))
        for skill, projects in sorted(uses.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
            last = data["last"].get(skill)
            lines.append("%-34s %5d %8d  %s" % (skill, sum(projects.values()), len(projects),
                                                last.strftime("%Y-%m-%d") if last else "unknown"))
    else:
        lines.append("No skill runs found in this window.")
    lines.append("")
    if idle_error:
        lines.append("Could not read the automatic-skill list: %s" % idle_error)
    elif idle:
        lines.append("Automatic skills with no runs (their names load every session):")
        lines += ["  %-34s %5d chars   skill-audit mode %s shelf" % (n, size, n) for n, size in idle[:20]]
        if len(idle) > 20:
            lines.append("  ...and %d more" % (len(idle) - 20))
        lines.append("Total listing size for these: %d characters. Nothing was changed." % sum(s for _, s in idle))
    else:
        lines.append("Every automatic skill ran at least once in this window.")
    return lines


# ---------------------------------------------------------------- entry

def main(argv: List[str], home: Path) -> int:
    arg = argparse.ArgumentParser(prog="skill-audit")
    commands = arg.add_subparsers(dest="command", required=True)
    for label, text in (("where", "show which projects carry which skills"),
                        ("usage", "count real skill runs per project from session logs")):
        sub = commands.add_parser(label, help=text)
        sub.add_argument("--root", default="~/Projects", help="folder that holds your projects")
        sub.add_argument("--by-project", action="store_true", help="group by project, not by skill")
        if label == "where":
            sub.add_argument("name", nargs="?")
        else:
            sub.add_argument("--days", type=int, default=60)
            sub.add_argument("--logs", help="Claude Code logs folder (default ~/.claude/projects)")
    args = arg.parse_args(argv)
    root = Path(args.root).expanduser().resolve(strict=False)
    if not root.is_dir():
        print("skill-audit: not a folder: %s" % root, file=sys.stderr)
        return 2
    records = project_skills(root)
    if args.command == "where":
        print("\n".join(where_lines(records, args.name, args.by_project)))
        return 0
    if args.days < 1:
        print("skill-audit: --days must be at least 1", file=sys.stderr)
        return 2
    logs = Path(args.logs).expanduser() if args.logs else home / ".claude" / "projects"
    data = collect_usage(logs, root, known_skill_names(home, records), args.days)
    idle, idle_error = None, None
    if data["found_logs"]:
        try:
            idle = idle_pocket_skills(home, set(data["uses"]))
        except Exception as exc:  # the usage table is still worth printing
            idle_error = str(exc)
    print("\n".join(usage_lines(data, logs, args.days, args.by_project, idle, idle_error)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], Path.home().resolve()))
