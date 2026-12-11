#!/usr/bin/env python3
"""Offline inventory, audit, and management of personal agent skills."""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:  # Python 3.11+.  The fallback keeps the promised clean-Mac support.
    import tomllib
except ImportError:  # pragma: no cover - exercised on macOS Python 3.9/3.10
    tomllib = None

VERSION = "1.4.0"
PATHS_VERIFIED = "2026-08-06"
# Re-verified 2026-08-06 against primary vendor sources, not summaries:
#   Claude    code.claude.com/docs/en/skills  -> ~/.claude/skills, enterprise>personal>project
#   Codex     learn.chatgpt.com/docs/build-skills -> $HOME/.agents/skills, /etc/codex/skills
#   Gemini    github.com/google-gemini/gemini-cli docs/cli/using-agent-skills.md
#   Antigravity antigravity.google/docs/skills -> ~/.gemini/config/skills,
#               workspace .agents/skills (plus legacy .agent/skills)
# Re-verify quarterly: vendors have moved them.
GLOBAL_PATHS = {
    "claude": ("~/.claude/skills",),
    # Codex moved to ~/.agents/skills, but the old path still holds installs on
    # any machine set up before the move, and scanning a missing directory costs
    # nothing. Dropping it made 26 real skills invisible on this machine.
    # /etc/codex/skills is the documented system/admin location. It is not on
    # this machine, but scanning a missing directory costs nothing and an
    # admin-installed skill you cannot see is exactly the failure this tool exists to catch.
    "codex": ("~/.agents/skills", "~/.codex/skills", "/etc/codex/skills"),
    "gemini": ("~/.agents/skills", "~/.gemini/skills"),
    "antigravity": ("~/.gemini/config/skills",),
    # Claude Desktop caches the account's synced skills under two identifiers it
    # assigns, so the '*' segments are load-bearing — there is no fixed path.
    # Observed on macOS 2026-08-04; this is one machine, not documentation, and
    # it is a cache the app owns, so treat a miss as "not synced yet", never as
    # "no skills". Linux/Windows equivalents are unverified and not listed.
    "claude-desktop": (
        "~/Library/Application Support/Claude/local-agent-mode-sessions/skills-plugin/*/*/skills",
    ),
}
ANTIGRAVITY_NON_PORTABLE = ("~/.gemini/antigravity/skills",
                            "~/.gemini/antigravity-cli/skills")
TOOLS = ("claude", "codex", "gemini", "antigravity", "claude-desktop")
INVOCATION_STATES = ("POCKET", "SHELF", "UNKNOWN", "DISABLED")
# The Desktop cache and filesystem skills are distinct inventories. Claude Code
# can also sync from the account, a runtime source the filesystem audit does not
# model as a local discovery path.
DESKTOP = "claude-desktop"
# Skills you did not write and cannot edit: Anthropic's Desktop built-ins and
# Codex's bundled .system skills. Their quality findings are demoted to notice
# so a vendor's wording can never fail your --strict run. They are NOT hidden:
# their descriptions still consume real listing budget, so you need to see them.
# Matched on the `.system` directory rather than the full `~/.codex/skills/...`
# path, so a Codex install that keeps its skills anywhere else still matches.
VENDOR_MARKERS = ("/.system/",)
QUALITY_CODES = {"thin_description", "bloated_description", "missing_trigger",
                 "vague_description", "late_job_noun", "oversized_body",
                 "unknown_field", "overlap", "intent_shadow",
                 # A vendor's malformed/unsupported frontmatter is as
                 # unfixable as its wording; no edit of yours changes it.
                 "unparseable_field"}
CONTEXT_WINDOW_DEFAULT = 200000  # conservative default when config is absent
CLAUDE_ENTRY_CAP = 1536
CODEX_BUDGET_FRACTION = 0.02
CLAUDE_BUDGET_FRACTION = 0.01
STOPWORDS = {
    "when", "user", "asks", "use", "this", "that", "with", "from", "should",
    "would", "will", "trigger", "triggers", "skill", "used", "using", "about",
    "into", "also", "like", "such", "their", "they", "them", "have", "been",
    "more", "most", "then", "than", "these", "those", "what", "which", "does",
    "create", "generate", "write", "make", "help", "content", "and", "the", "for",
    "are", "you", "your", "our", "all", "can", "but", "not", "only", "any",
    # Trigger boilerplate carries no job ownership signal. Personal skills use
    # "Ryan says" where portable skills use "the user asks"; timing verbs are
    # likewise routing syntax, not evidence that two jobs overlap.
    "ryan", "say", "says", "before", "after", "start", "end", "work", "build",
    "building", "something",
}
VAGUE_WORDS = {"helps", "help", "general", "various", "anything", "assists", "assist", "things"}
FINDING_CODES = {
    "no_frontmatter", "unparseable_field", "unknown_field", "missing_description",
    "name_mismatch", "invalid_name", "invalid_description", "invalid_compatibility",
    "invalid_metadata", "thin_description", "bloated_description", "missing_trigger",
    "vague_description", "late_job_noun", "oversized_body", "broken_symlink",
    "double_link", "non_portable_path", "mode_disagreement", "name_collision",
    "overlap", "budget_exceeded", "entry_cap_exceeded", "pocket_count",
    "intended_shelf_pocket", "intended_pocket_shelf", "intended_missing",
    "config_error", "unreadable", "suppress_unmatched", "dangling_reference",
    "intent_shadow",
}
# A body pointing at another skill's file. Only path-shaped mentions count: a
# bare skill name in prose is indistinguishable from ordinary English.
REFERENCE_RE = re.compile(r"\bskills/([A-Za-z0-9][\w.-]*)/SKILL\.md", re.I)
KNOWN_FIELDS = {
    "name", "description", "allowed-tools", "disable-model-invocation", "paths",
    "when_to_use", "license", "metadata", "compatibility", "argument-hint",
}
# Documented agents/openai.yaml blocks whose nested shape the one-level parser
# cannot read. None of them affects invocation mode, so reporting them as
# unparseable was noise about a correct file.
CODEX_NESTED_BLOCKS = ("dependencies", "interface", "tools")
# Overlap labels are joined with this, and config pair entries are split on it.
PAIR_SEPARATOR = " / "
# The documented config shape. A section mapped to None is a free-form table of
# string -> string; anything not listed here is ignored rather than validated.
CONFIG_SHAPE = {
    "pocket": {"skills": list},
    "ownership": None,
    "overlap": {"suppress": list},
    "budget": {"context_window": int},
}
BOOLS = {"true": True, "yes": True, "on": True, "1": True,
         "false": False, "no": False, "off": False, "0": False}
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def finding(severity: str, code: str, message: str, skill: str = "",
            path: str = "", line: Optional[int] = None) -> Dict[str, Any]:
    assert code in FINDING_CODES, "unregistered finding code: %s" % code
    assert severity in ("error", "warning", "notice"), severity
    suffix = "" if line is None else " (line %d)" % line
    return {"severity": severity, "code": code, "skill": skill, "path": path,
            "message": message + suffix, "line": line}


def parse_scalar(value: str) -> Tuple[bool, Any]:
    value = value.strip()
    if not value:
        return True, ""
    if value[0:1] in ("'", '"'):
        if len(value) < 2 or value[-1] != value[0]:
            return False, None
        return True, value[1:-1]
    if value.startswith("["):
        if not value.endswith("]"):
            return False, None
        values = []
        parts = split_flow_list(value[1:-1])
        if parts is None:
            return False, None
        for part in parts:
            ok, item = parse_scalar(part)
            if not ok or isinstance(item, list):
                return False, None
            values.append(item)
        return True, values
    # Anchors, aliases, tags and reserved indicators are a sixth form this
    # parser does not support. Flag them rather than storing "&ref value".
    if value[0] in "&*!@`":
        return False, None
    # ": " and " #" genuinely terminate a YAML plain scalar; a bare "#" does not
    # (so "C# refactoring" is valid and must not be rejected).
    if any(mark in value for mark in ("{", "}", " #", ": ")):
        return False, None
    return True, value


def split_flow_list(value: str) -> Optional[List[str]]:
    """Split a YAML flow-list body without splitting commas inside quotes."""
    parts: List[str] = []
    current: List[str] = []
    quote = ""
    for character in value:
        if character in ("'", '"'):
            if not quote:
                quote = character
            elif quote == character:
                quote = ""
        if character == "," and not quote:
            parts.append("".join(current))
            current = []
        else:
            current.append(character)
    if quote:
        return None
    parts.append("".join(current))
    return parts


def parse_frontmatter(text: str, nested_policy: bool = False) -> Tuple[Optional[Dict[str, Any]], List[Tuple[str, int]], bool]:
    """Parse exactly the intentionally small YAML subset from the brief."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, [], False
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, [("frontmatter", 1)], True
    data: Dict[str, Any] = {}
    bad: List[Tuple[str, int]] = []
    i = 1
    key_line = re.compile(r"^([A-Za-z0-9_-]+):(?:[ ](.*)|[ ]*)$")
    while i < end:
        raw = lines[i]
        # A whole-line comment is legal YAML and common in a hand-written
        # agents/openai.yaml. Reporting one as an unparseable field made a valid
        # file look broken.
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        match = key_line.match(raw)
        if not match:
            bad.append(("frontmatter", i + 1))
            i += 1
            continue
        key, value = match.group(1), match.group(2) or ""
        line_no = i + 1
        if value in ("|", ">"):
            block, indent = [], None
            i += 1
            while i < end and (not lines[i].strip() or lines[i][0].isspace()):
                if lines[i].strip():
                    current = len(lines[i]) - len(lines[i].lstrip())
                    indent = current if indent is None else min(indent, current)
                block.append(lines[i])
                i += 1
            if indent is None:
                bad.append((key, line_no))
                continue
            stripped = [line[indent:] if line.strip() else "" for line in block]
            data[key] = ("\n".join(stripped) if value == "|" else " ".join(x.strip() for x in stripped)).strip()
            continue
        if value == "":
            children = []
            while i + 1 < end and (not lines[i + 1].strip() or lines[i + 1][0].isspace()):
                i += 1
                if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                    children.append((lines[i], i + 1))
            if not children:
                data[key] = {} if key == "metadata" else ""
                i += 1
                continue
            # Agent Skills defines `metadata` as a string-to-string mapping.
            # Other blank-valued frontmatter fields remain block lists unless
            # the caller explicitly asks for the nested openai.yaml policy
            # subset. Treating every mapping as a list made valid portable
            # metadata look malformed.
            if nested_policy or key == "metadata":
                mapping = {}
                for child, child_line in children:
                    child_match = re.match(r"^\s+([A-Za-z0-9_-]+):[ ](.*)$", child)
                    if not child_match:
                        bad.append((key, child_line))
                        continue
                    ok, parsed = parse_scalar(child_match.group(2))
                    if not ok:
                        bad.append((child_match.group(1), child_line))
                    else:
                        mapping[child_match.group(1)] = parsed
                data[key] = mapping
            else:
                values = []
                for child, child_line in children:
                    item = re.match(r"^\s+-[ ](.+)$", child)
                    if not item:
                        bad.append((key, child_line))
                        continue
                    ok, parsed = parse_scalar(item.group(1))
                    if not ok or isinstance(parsed, list):
                        bad.append((key, child_line))
                    else:
                        values.append(parsed)
                data[key] = values
            i += 1
            continue
        # A plain scalar may continue on more-indented lines; YAML folds them
        # with single spaces. Without this the value was silently TRUNCATED at
        # the first newline, and every downstream check — trigger language,
        # length, overlap tokens, budget — then ran on a partial description.
        if value and value[0] not in "'\"[":
            while (i + 1 < end and lines[i + 1].strip() and lines[i + 1][0].isspace()
                   and not re.match(r"^\s+-[ ]", lines[i + 1])
                   and not key_line.match(lines[i + 1].strip())):
                i += 1
                value += " " + lines[i].strip()
        ok, parsed = parse_scalar(value)
        if not ok:
            bad.append((key, line_no))
        else:
            data[key] = parsed
        i += 1
    return data, bad, True


def bool_value(value: Any) -> Optional[bool]:
    return BOOLS.get(str(value).lower())


def safe_read(path: Path) -> Tuple[Optional[str], Optional[str]]:
    try:
        return path.read_text(encoding="utf-8"), None
    except (OSError, UnicodeError) as exc:
        return None, str(exc)


def paths_under(root: Path) -> Tuple[List[Path], List[Path]]:
    """Skill directories under root, plus every broken symlink met on the way."""
    if not root.exists(): return [], []
    found: List[Path] = []
    broken: List[Path] = []
    try:
        for current, dirs, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            if "SKILL.md" in files:
                found.append(current_path)
            # os.walk intentionally does not descend symlinked directories, but
            # a symlink itself is a valid skill directory in the recommended
            # one-source-folder setup.
            for directory in dirs:
                candidate = current_path / directory
                if candidate.is_symlink() and (candidate / "SKILL.md").is_file():
                    found.append(candidate)
            # A dangling link is not a directory, so os.walk reports it under
            # `files`. Collecting it here is what makes depth > 1 visible: the
            # old iterdir pass in scan_root only ever saw the root's children.
            for name in files:
                candidate = current_path / name
                if candidate.is_symlink() and not candidate.exists():
                    broken.append(candidate)
    except OSError:
        pass
    return found, broken


def expand_root(raw: str) -> List[Path]:
    """Expand one configured location, which may be a glob.

    A '*' means the vendor nests the directory under identifiers that cannot be
    predicted, so every match is a real root. A pattern that matches nothing is
    returned as-is so it still shows up in locations_scanned as 'not present' —
    a location that silently vanishes from the summary is the one failure mode
    this tool exists to prevent.
    """
    expanded = os.path.expanduser(raw)
    if "*" not in expanded: return [Path(expanded)]
    matches = sorted(glob.glob(expanded))
    return [Path(match) for match in matches] if matches else [Path(expanded)]


def desktop_states(skill_dir: Path) -> Optional[bool]:
    """Claude Desktop's per-skill 'enabled' flag, from the sibling manifest.

    This is Desktop's equivalent of disable-model-invocation, and reading it
    beats assuming POCKET: the field demonstrably exists, so guessing would be
    the same mistake as inventing any other host state without a readable flag.
    Returns None when the manifest is missing or unreadable, which the caller
    reports as UNKNOWN. Only a literal JSON boolean counts: an entry with no
    'enabled' key, or a truthy stand-in like "true" or 1, is an absent signal,
    and coercing it with bool() would silently invent SHELF for a skill whose
    mode the manifest never stated.
    """
    manifest = skill_dir.parent.parent / "manifest.json"
    text, error = safe_read(manifest)
    if error or not text: return None
    try:
        entries = json.loads(text).get("skills", [])
    except (ValueError, AttributeError):
        return None
    for entry in entries:
        if isinstance(entry, dict) and entry.get("name") == skill_dir.name:
            enabled = entry.get("enabled")
            return enabled if isinstance(enabled, bool) else None
    return None


def path_family(root: Path) -> str:
    """Which cupboard a root belongs to: .agents, .gemini, .claude, .codex, or other.

    Gemini reads both .agents/skills and .gemini/skills at the same tier, and
    resolves a same-tier tie in favour of .agents, so the family is needed to
    tell those two apart.

    Walks from the leaf so the *nearest* marker wins: a repo that happens to sit
    under ~/.agents still has its own .claude/skills classified as claude.
    """
    for part in reversed(Path(root).parts):
        if part in (".agents", ".agent", ".gemini", ".claude", ".codex"): return part[1:]
    return "other"


def scan_root(root: Path, tool: str, label: str, nested: bool = False,
              repo_context: Optional[str] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    records, problems = [], []
    if root.is_symlink() and not root.exists():
        return records, [finding("warning", "broken_symlink", "Broken symlink", path=str(root))]
    if not root.exists(): return records, []
    try:  # paths_under swallows OSError; probe first so an unreadable root still reports.
        os.scandir(root).close()
    except OSError as exc:
        return records, [finding("warning", "unreadable", "Cannot scan location: %s" % exc, path=str(root))]
    skill_dirs, broken = paths_under(root)
    problems.extend(finding("warning", "broken_symlink", "Broken symlink", path=str(p)) for p in broken)
    prec_key = "%s:%s" % (path_family(root), label)
    for skill_dir in skill_dirs:
        file_path = skill_dir / "SKILL.md"
        try: real = str(skill_dir.resolve(strict=True))
        except OSError:
            problems.append(finding("warning", "broken_symlink", "Broken skill path", path=str(skill_dir))); continue
        records.append({"source": str(skill_dir), "real_path": real, "file": str(file_path),
                        "tool": tool, "label": label, "nested": nested,
                        "precedence_key": prec_key, "repo_context": repo_context})
    return records, problems


def entry_identity(path: str) -> Any:
    """What makes two paths the same filesystem entry, for dedupe purposes.

    lstat does not follow the final component but does follow the parents, so
    alternate routes to one link (~/.agents/skills -> ~/.claude/skills) share a
    (device, inode) while two distinct links never do — which is exactly the
    line between an alias and a second thing to clean up.
    """
    try:
        info = os.lstat(path)
        return (info.st_dev, info.st_ino)
    except OSError:  # vanished mid-scan, or a path that was never on disk
        return os.path.realpath(path)


def dedupe_scan_findings(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One dead link reachable from four cupboards is one problem, not four.

    Coalescing is by identity of the entry itself (see entry_identity), NOT by
    realpath: a dangling link realpaths to its missing *target*, so two separate
    links aimed at the same absent path collapsed into one finding and the
    second one silently never got cleaned up.
    """
    seen, kept = set(), []
    for item in findings:
        key = (item["code"], entry_identity(item["path"]) if item["path"] else item["skill"])
        if key in seen: continue
        seen.add(key); kept.append(item)
    return kept


# Never worth walking for skills, and expensive on a monorepo.
PRUNE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist",
              "build", ".next", ".tox", ".mypy_cache", ".pytest_cache", "target"}


def project_roots(repo: Path) -> Iterable[Tuple[Path, str, bool]]:
    direct = ((repo / ".claude/skills", "claude"), (repo / ".agents/skills", "codex"),
              (repo / ".agents/skills", "gemini"), (repo / ".gemini/skills", "gemini"),
              (repo / ".agents/skills", "antigravity"),
              (repo / ".agent/skills", "antigravity"))
    for path, tool in direct: yield path, tool, False
    try:
        for current, dirs, _ in os.walk(repo, followlinks=False):
            current_path = Path(current)
            dirs[:] = [d for d in dirs if d not in PRUNE_DIRS]
            if current_path == repo: continue
            for marker, tool in ((".claude", "claude"), (".agents", "codex"),
                                 (".agents", "gemini"), (".gemini", "gemini"),
                                 (".agents", "antigravity"), (".agent", "antigravity")):
                candidate = current_path / marker / "skills"
                if candidate.exists():
                    yield candidate, tool, True
                    if marker in dirs: dirs.remove(marker)
    except OSError:
        return


def expand_for_home(raw: str, home: Path) -> Path:
    """Expand a leading ~/ against the audited home, including test homes."""
    if raw == "~": return home
    if raw.startswith("~/"): return home / raw[2:]
    return Path(raw)


def toml_value_prefix(value: str) -> str:
    """Drop a TOML inline comment without treating # inside quotes as one."""
    quote = ""
    escaped = False
    kept = []
    for character in value.strip():
        if escaped:
            kept.append(character); escaped = False; continue
        if character == "\\" and quote == '"':
            kept.append(character); escaped = True; continue
        if character in ("'", '"'):
            quote = "" if quote == character else (character if not quote else quote)
        if character == "#" and not quote: break
        kept.append(character)
    return "".join(kept).strip()


def parse_toml_string(value: str) -> Optional[str]:
    """Parse the basic/literal strings used by Codex skill config entries."""
    value = toml_value_prefix(value)
    if len(value) < 2 or value[0] not in ("'", '"') or value[-1] != value[0]:
        return None
    if value[0] == "'": return value[1:-1]
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    return parsed if isinstance(parsed, str) else None


def codex_skill_config(home: Path) -> Tuple[Dict[str, bool], Optional[str]]:
    """Read Codex's [[skills.config]] path/enabled overrides.

    The narrow fallback deliberately scans only this documented array-of-tables
    shape. It therefore works on macOS Python 3.9 without pretending to parse
    unrelated modern TOML in the rest of ~/.codex/config.toml.
    """
    config_path = home / ".codex/config.toml"
    if not config_path.exists(): return {}, None
    text, error = safe_read(config_path)
    if error:
        return {}, error
    if text is None:
        return {}, None
    entries: List[Dict[str, Any]] = []
    parsed_error = None
    if tomllib:
        try:
            document = tomllib.loads(text)
            skills_table = document.get("skills") or {}
            if not isinstance(skills_table, dict):
                parsed_error = "skills is not a table"
            else:
                raw_entries = skills_table.get("config", [])
                if not isinstance(raw_entries, list):
                    parsed_error = "skills.config is not an array of tables"
                else:
                    entries = [item for item in raw_entries if isinstance(item, dict)]
                    if len(entries) != len(raw_entries):
                        parsed_error = "skills.config contains a non-table entry"
        except (ValueError, AttributeError) as exc:
            parsed_error = str(exc)
    if not entries:
        current: Optional[Dict[str, Any]] = None
        fallback_section = ""
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line == "[[skills.config]]":
                if current is not None: entries.append(current)
                current = {}
                fallback_section = "skills.config"
                continue
            if line.startswith("["):
                if current is not None: entries.append(current)
                current = None
                fallback_section = "skills" if line == "[skills]" else ""
                continue
            if current is None:
                if fallback_section == "skills" and re.match(r"^config\s*=", line):
                    parsed_error = parsed_error or "skills.config is not an array of tables"
                continue
            item = re.match(r"^(path|name|enabled)\s*=\s*(.+)$", line)
            if not item: continue
            key, raw_value = item.groups()
            if key in ("path", "name"): current[key] = parse_toml_string(raw_value)
            else:
                value = toml_value_prefix(raw_value).lower()
                current[key] = {"true": True, "false": False}.get(value)
        if current is not None: entries.append(current)
    result = {}
    malformed = False
    for entry in entries:
        raw_path, name, enabled = entry.get("path"), entry.get("name"), entry.get("enabled", True)
        if not isinstance(enabled, bool) or ("name" in entry) == ("path" in entry):
            malformed = True; continue
        if isinstance(name, str) and name:
            key = "name:" + name
        elif isinstance(raw_path, str) and raw_path:
            candidate = expand_for_home(raw_path, home)
            if candidate.name == "SKILL.md": candidate = candidate.parent
            key = str(candidate.resolve(strict=False))
        else:
            malformed = True; continue
        result.pop(key, None)
        result[key] = enabled
    problems = []
    if parsed_error: problems.append(parsed_error)
    if malformed: problems.append("one or more [[skills.config]] entries have an invalid name, path, or enabled value")
    return result, "; ".join(problems) or None


def claude_skill_overrides(home: Path) -> Tuple[Dict[str, str], Optional[str]]:
    """Read Claude Code's user-level skillOverrides setting."""
    settings_path = home / ".claude/settings.json"
    if not settings_path.exists(): return {}, None
    text, error = safe_read(settings_path)
    if error:
        return {}, error
    if text is None:
        return {}, None
    try:
        document = json.loads(text)
        overrides = document.get("skillOverrides", {})
    except (ValueError, AttributeError) as exc:
        return {}, str(exc)
    if not isinstance(overrides, dict):
        return {}, "skillOverrides is not an object"
    allowed = {"on", "name-only", "user-invocable-only", "off"}
    result = {name: value for name, value in overrides.items()
              if isinstance(name, str) and isinstance(value, str) and value in allowed}
    if len(result) != len(overrides):
        return result, "skillOverrides contains an unsupported name or mode"
    return result, None


def gemini_system_settings_paths() -> Tuple[Path, Path]:
    """Persistent Gemini CLI system-default and system-override locations."""
    defaults_override = os.environ.get("GEMINI_CLI_SYSTEM_DEFAULTS_PATH")
    settings_override = os.environ.get("GEMINI_CLI_SYSTEM_SETTINGS_PATH")
    if sys.platform == "darwin":
        base = Path("/Library/Application Support/GeminiCli")
    elif os.name == "nt":  # pragma: no cover - exercised on Windows
        base = Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "gemini-cli"
    else:  # pragma: no cover - exercised on Linux
        base = Path("/etc/gemini-cli")
    return (Path(defaults_override) if defaults_override else base / "system-defaults.json",
            Path(settings_override) if settings_override else base / "settings.json")


def gemini_settings_layer(path: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    """Read only the persistent Gemini fields that affect skill visibility."""
    if not path.exists(): return {}, None
    text, error = safe_read(path)
    if error: return {}, error
    try:
        document = json.loads(text or "")
    except ValueError as exc:
        return {}, str(exc)
    if not isinstance(document, dict): return {}, "top level is not an object"
    layer: Dict[str, Any] = {}
    problems = []
    if "skills" in document:
        skills = document["skills"]
        if not isinstance(skills, dict):
            problems.append("skills is not an object")
        else:
            if "enabled" in skills:
                if isinstance(skills["enabled"], bool): layer["enabled"] = skills["enabled"]
                else: problems.append("skills.enabled is not a boolean")
            if "disabled" in skills:
                disabled = skills["disabled"]
                if isinstance(disabled, list) and all(isinstance(name, str) and name for name in disabled):
                    layer["disabled"] = set(disabled)
                else:
                    problems.append("skills.disabled is not a list of non-empty strings")
    if "admin" in document:
        admin = document["admin"]
        if not isinstance(admin, dict):
            problems.append("admin is not an object")
        elif "skills" in admin:
            admin_skills = admin["skills"]
            if not isinstance(admin_skills, dict):
                problems.append("admin.skills is not an object")
            elif "enabled" in admin_skills:
                if isinstance(admin_skills["enabled"], bool):
                    layer["admin_enabled"] = admin_skills["enabled"]
                else:
                    problems.append("admin.skills.enabled is not a boolean")
    return layer, "; ".join(problems) or None


def gemini_skill_contexts(home: Path, repos: Iterable[str]) -> Tuple[Dict[Optional[str], Dict[str, Any]], Dict[str, str]]:
    """Resolve Gemini's persistent settings for each audited workspace.

    `skills.disabled` uses union merging. Boolean flags use normal precedence:
    defaults, system defaults, user, workspace, then the system override. An
    explicitly passed repo is treated as the workspace context being audited.
    """
    repo_paths = []
    for raw in repos:
        resolved = str(Path(raw).expanduser().resolve(strict=False))
        if resolved not in repo_paths: repo_paths.append(resolved)
    context_keys: List[Optional[str]] = repo_paths or [None]
    # Tests and callers that inject an alternate home must not inherit the real
    # machine's admin settings. The public CLI has no --home flag; this branch is
    # solely the dependency-free test seam used throughout this module.
    include_system = home.resolve(strict=False) == Path.home().resolve(strict=False)
    system_defaults, system_override = gemini_system_settings_paths()
    cache: Dict[str, Tuple[Dict[str, Any], Optional[str]]] = {}
    errors: Dict[str, str] = {}

    def read(path: Path) -> Dict[str, Any]:
        key = str(path)
        if key not in cache: cache[key] = gemini_settings_layer(path)
        layer, problem = cache[key]
        if problem: errors[key] = problem
        return layer

    contexts: Dict[Optional[str], Dict[str, Any]] = {}
    for repo in context_keys:
        paths = []
        if include_system: paths.append(system_defaults)
        paths.append(home / ".gemini/settings.json")
        if repo is not None: paths.append(Path(repo) / ".gemini/settings.json")
        if include_system: paths.append(system_override)
        enabled, admin_enabled, disabled, valid = True, True, set(), True
        for path in paths:
            layer = read(path)
            if str(path) in errors: valid = False
            if "enabled" in layer: enabled = layer["enabled"]
            if "admin_enabled" in layer: admin_enabled = layer["admin_enabled"]
            disabled |= layer.get("disabled", set())
        contexts[repo] = {"enabled": enabled and admin_enabled,
                          "disabled": disabled, "valid": valid}
    return contexts, errors


def parse_config(path: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    if not path.exists(): return {}, None
    try:
        raw = path.read_bytes()
        if tomllib: return tomllib.loads(raw.decode("utf-8")), None
        # Compatibility fallback for exactly the documented config shape.
        section, result = "", {}
        for line in raw.decode("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"): continue
            sec = re.match(r"^\[([A-Za-z0-9_-]+)\]$", line)
            if sec: section = sec.group(1); result.setdefault(section, {}); continue
            item = re.match(r'^"?([^"=]+?)"?\s*=\s*(.+)$', line)
            if not item or not section: raise ValueError("unsupported TOML syntax")
            key, value = item.group(1).strip(), item.group(2).strip()
            if value.startswith("["):
                result[section][key] = [x.strip().strip('"\'') for x in value[1:-1].split(",") if x.strip()]
            elif value.isdigit(): result[section][key] = int(value)
            else: result[section][key] = value.strip('"\'')
        return result, None
    except (OSError, UnicodeError, ValueError) as exc:
        return {}, str(exc)


def validated_config(config: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Drop config values that parse as TOML but are the wrong shape.

    Every consumer of this dictionary indexes, iterates, or coerces it. Valid
    TOML with a scalar where a list belongs used to raise out of the run and
    exit 3 — the one outcome a read-only audit must never produce. Unknown
    sections pass through untouched: this validates the documented shape, it
    does not police the file.
    """
    if not isinstance(config, dict): return {}, ["top level is not a table"]
    clean, problems = {}, []
    for section, value in config.items():
        if section not in CONFIG_SHAPE:
            clean[section] = value
            continue
        if not isinstance(value, dict):
            problems.append("[%s] is not a table" % section)
            continue
        fields = CONFIG_SHAPE[section]
        if fields is None:  # ownership: a free-form table of string -> string
            clean[section] = {key: val for key, val in value.items() if isinstance(val, str)}
            problems += ["[%s] %s is not a string" % (section, key) for key in sorted(set(value) - set(clean[section]))]
            continue
        kept = {}
        for key, val in value.items():
            expected = fields.get(key)
            if expected is None: kept[key] = val
            elif expected is list:
                if isinstance(val, list) and all(isinstance(item, str) for item in val): kept[key] = val
                else: problems.append("[%s] %s must be a list of strings" % (section, key))
            # bool is an int subclass, and `context_window = true` would quietly
            # become a one-character budget.
            elif isinstance(val, int) and not isinstance(val, bool) and val > 0: kept[key] = val
            else: problems.append("[%s] %s must be a positive integer" % (section, key))
        clean[section] = kept
    return clean, problems


def description_tokens(description: str) -> Set[str]:
    return {word for word in re.split(r"\W+", description.lower())
            if len(word) >= 4 and word not in STOPWORDS}


def is_vague(description: str) -> bool:
    words = {word for word in re.split(r"\W+", description.lower()) if len(word) >= 3 and word not in STOPWORDS}
    return bool(words) and words <= VAGUE_WORDS


def quoted_phrases(description: str) -> Set[str]:
    return {match.group(2).lower() for match in re.finditer(r"(['\"])(.+?)\1", description) if match.group(2).strip()}


def reciprocal_boundary(first: Dict[str, Any], second: Dict[str, Any]) -> bool:
    """Both descriptions name the adjacent skill and explicitly decline it."""
    markers = ("do not use", "don't use", "hand ", "handoff")
    first_text, second_text = first["description"].casefold(), second["description"].casefold()
    return (second["name"].casefold() in first_text and any(mark in first_text for mark in markers)
            and first["name"].casefold() in second_text and any(mark in second_text for mark in markers))


def gemini_invocation_state(name: str, entries: List[Dict[str, Any]],
                             contexts: Dict[Optional[str], Dict[str, Any]]) -> Tuple[str, Optional[str]]:
    """Collapse workspace-specific Gemini settings into the audit vocabulary.

    A global occurrence is visible in every audited workspace, so POCKET in any
    context wins the broad library state. A project-only occurrence uses only
    the workspace(s) from which that real bundle was discovered.
    """
    gemini_entries = [entry for entry in entries if entry["tool"] == "gemini"]
    if not gemini_entries or not contexts: return "UNKNOWN", None
    if any(entry.get("repo_context") is None for entry in gemini_entries):
        relevant = list(contexts.values())
    else:
        keys = {entry.get("repo_context") for entry in gemini_entries}
        relevant = [contexts[key] for key in keys if key in contexts]
    if not relevant: return "UNKNOWN", None
    outcomes = []
    for context in relevant:
        if not context.get("valid", False): outcomes.append("UNKNOWN")
        elif not context.get("enabled", True) or name in context.get("disabled", set()):
            outcomes.append("DISABLED")
        else:
            outcomes.append("POCKET")
    if "POCKET" in outcomes: state = "POCKET"
    elif "UNKNOWN" in outcomes: state = "UNKNOWN"
    else: state = "DISABLED"
    override = None
    if outcomes and all(outcome == "DISABLED" for outcome in outcomes): override = "disabled"
    elif "DISABLED" in outcomes: override = "mixed"
    return state, override


def antigravity_exclusions(home: Path) -> Tuple[Set[str], Optional[str]]:
    path = home / ".gemini/config/skills.json"
    if not path.exists():
        return set(), None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        exclude = manifest.get("exclude", [])
        if not isinstance(exclude, list) or not all(isinstance(name, str) for name in exclude):
            raise ValueError("exclude must be a list of strings")
        return set(exclude), None
    except (OSError, ValueError, AttributeError) as exc:
        return set(), str(exc)


def classify_skill(real_path: str, entries: List[Dict[str, Any]], findings: List[Dict[str, Any]],
                   claude_overrides: Optional[Dict[str, str]] = None,
                   codex_config: Optional[Dict[str, bool]] = None,
                   gemini_contexts: Optional[Dict[Optional[str], Dict[str, Any]]] = None,
                   claude_config_valid: bool = True,
                   codex_config_valid: bool = True,
                   antigravity_disabled: Optional[Set[str]] = None) -> Dict[str, Any]:
    skill_dir = Path(real_path)
    text, error = safe_read(skill_dir / "SKILL.md")
    name = skill_dir.name
    parsed, malformed, has_frontmatter = parse_frontmatter(text or "")
    if error:
        findings.append(finding("error", "unreadable", "SKILL.md is not readable: %s" % error, name, real_path))
        parsed = {}; has_frontmatter = False
    if not has_frontmatter:
        findings.append(finding("error", "no_frontmatter", "No frontmatter block", name, real_path))
    parsed = parsed or {}
    for field, line in malformed:
        severity = "error" if field == "description" or "description" not in parsed else "warning"
        hint = " — a plain scalar cannot contain ': ' or ' #'; wrap the value in quotes" if field == "description" else ""
        findings.append(finding(severity, "unparseable_field", "Unparseable field '%s'%s" % (field, hint), name, real_path, line))
    for field in parsed:
        if field not in KNOWN_FIELDS:
            findings.append(finding("notice", "unknown_field", "Unrecognized field '%s'" % field, name, real_path))
    description = parsed.get("description")
    if "disable-model-invocation" in parsed and bool_value(parsed["disable-model-invocation"]) is None:
        findings.append(finding("warning", "unparseable_field", "Invalid boolean disable-model-invocation", name, real_path))
    if not isinstance(description, str) or not description.strip():
        findings.append(finding("error", "missing_description", "Missing or unreadable description", name, real_path))
        description = ""
    directory_name_valid = len(name) <= 64 and bool(SKILL_NAME_RE.fullmatch(name))
    if not directory_name_valid:
        findings.append(finding("error", "invalid_name",
                                "Directory name must be 1-64 lowercase letters, digits, and single hyphens",
                                name, real_path))
    if "name" in parsed:
        declared_name = parsed["name"]
        declared_name_valid = (isinstance(declared_name, str) and len(declared_name) <= 64
                               and bool(SKILL_NAME_RE.fullmatch(declared_name)))
        if not declared_name_valid and (declared_name != name or directory_name_valid):
            findings.append(finding("error", "invalid_name",
                                    "Frontmatter name must be 1-64 lowercase letters, digits, and single hyphens",
                                    name, real_path))
        if declared_name != name:
            findings.append(finding("warning", "name_mismatch", "Frontmatter name does not match directory name", name, real_path))
    compatibility = parsed.get("compatibility")
    if "compatibility" in parsed and (not isinstance(compatibility, str)
                                      or not compatibility or len(compatibility) > 500):
        findings.append(finding("error", "invalid_compatibility",
                                "Compatibility must be a non-empty string of at most 500 characters",
                                name, real_path))
    metadata = parsed.get("metadata")
    if "metadata" in parsed and (not isinstance(metadata, dict)
                                 or not all(isinstance(key, str) and isinstance(value, str)
                                            for key, value in metadata.items())):
        findings.append(finding("error", "invalid_metadata",
                                "Metadata must be a string-to-string mapping", name, real_path))
    if description:
        if len(description) < 40: findings.append(finding("warning", "thin_description", "Description is under 40 characters", name, real_path))
        if len(description) > 1024:
            findings.append(finding("error", "invalid_description",
                                    "Description exceeds the portable 1024-character maximum", name, real_path))
        elif len(description) > 500:
            findings.append(finding("warning", "bloated_description", "Description exceeds 500 characters", name, real_path))
        if not re.search(r"\b(use (?:when|before|after|at the (?:start|end) of)|trigger|when (the )?user|for .* requests?)\b", description, re.I):
            findings.append(finding("warning", "missing_trigger", "Description lacks trigger language", name, real_path))
        if is_vague(description):
            findings.append(finding("warning", "vague_description", "Description is too vague to route reliably", name, real_path))
        # A real "concrete noun" test needs POS tagging, which the stdlib does
        # not have. This checks for any distinctive (non-stopword, non-vague)
        # term up front instead, and the message claims exactly that and no more.
        if not description_tokens(description[:100]) - VAGUE_WORDS:
            findings.append(finding("notice", "late_job_noun", "First 100 characters contain no distinctive term", name, real_path))
    line_count = len((text or "").splitlines())
    if line_count > 500: findings.append(finding("warning", "oversized_body", "SKILL.md exceeds 500 lines", name, real_path))
    claude_shelf = bool_value(parsed.get("disable-model-invocation")) is True
    codex_file = skill_dir / "agents/openai.yaml"
    codex_shelf = False
    if codex_file.exists():
        policy_text, policy_error = safe_read(codex_file)
        policy, policy_bad, _ = parse_frontmatter(policy_text or "", nested_policy=True)
        synthetic_policy = policy is None and policy_text is not None
        # openai.yaml normally has no ---; parse its content as a synthetic block.
        if synthetic_policy:
            policy, policy_bad, _ = parse_frontmatter("---\n" + policy_text + "\n---\n", nested_policy=True)
        policy = policy or {}
        for field, line in policy_bad:
            if field in CODEX_NESTED_BLOCKS: continue
            findings.append(finding("warning", "unparseable_field", "Unparseable Codex policy field '%s'" % field, name, real_path, line - 1 if synthetic_policy else line))
        policy_value = policy.get("policy", {}).get("allow_implicit_invocation") if isinstance(policy.get("policy"), dict) else None
        parsed_bool = bool_value(policy_value)
        if policy_value is not None and parsed_bool is None:
            findings.append(finding("warning", "unparseable_field", "Invalid boolean allow_implicit_invocation", name, real_path))
        codex_shelf = parsed_bool is False
    visible = {entry["tool"] for entry in entries}
    desktop_enabled = desktop_states(skill_dir) if DESKTOP in visible else None
    claude_overrides = claude_overrides or {}
    codex_config = codex_config or {}
    host_overrides: Dict[str, str] = {}
    listing_descriptions = {tool: description for tool in visible}
    states = {}
    for tool in TOOLS:
        if tool not in visible: continue
        if tool == "claude":
            override = claude_overrides.get(name)
            if override:
                host_overrides[tool] = override
            if not claude_config_valid: states[tool] = "UNKNOWN"
            elif override == "off": states[tool] = "DISABLED"
            elif override == "user-invocable-only": states[tool] = "SHELF"
            elif override in ("on", "name-only"):
                states[tool] = "POCKET"
                if override == "name-only": listing_descriptions[tool] = ""
            else: states[tool] = "SHELF" if claude_shelf else "POCKET"
        elif tool == "codex":
            keys = {real_path, "name:" + name}
            enabled = next((codex_config[key] for key in reversed(codex_config) if key in keys), None)
            if enabled is not None: host_overrides[tool] = "enabled" if enabled else "disabled"
            if not codex_config_valid: states[tool] = "UNKNOWN"
            else: states[tool] = "DISABLED" if enabled is False else ("SHELF" if codex_shelf else "POCKET")
        elif tool == "gemini":
            states[tool], override = gemini_invocation_state(name, entries, gemini_contexts or {})
            if override: host_overrides[tool] = override
        elif tool == DESKTOP:
            states[tool] = "UNKNOWN" if desktop_enabled is None else ("POCKET" if desktop_enabled else "SHELF")
        elif name in (antigravity_disabled or set()):
            legacy = any(entry["tool"] == tool and entry["label"] == "non-portable" for entry in entries)
            states[tool] = "UNKNOWN" if legacy else "DISABLED"
            host_overrides[tool] = "manifest exclusion; legacy discovery present" if legacy else "manifest exclusion"
        else:
            states[tool] = "UNKNOWN"
    # A POCKET/SHELF disagreement is meaningful only between hosts that expose
    # both choices. Gemini is enabled-or-disabled, so comparing its default
    # POCKET with an intentional Claude/Codex SHELF creates an unavoidable false
    # warning. Desktop is a separate library and never shares this entry.
    known = {states[tool] for tool in ("claude", "codex")
             if states.get(tool) in ("POCKET", "SHELF")}
    if len(known) > 1:
        findings.append(finding("warning", "mode_disagreement", "Tools disagree on invocation mode", name, real_path))
    return {"name": name, "real_path": real_path, "file": str(skill_dir / "SKILL.md"),
            "library": DESKTOP if DESKTOP in visible else "local",
            "reachable_from": sorted({entry["source"] for entry in entries}), "tools": sorted(visible),
            "states": states, "line_count": line_count, "character_count": len(text or ""),
            "description": description, "listing_descriptions": listing_descriptions,
            "host_overrides": host_overrides, "nested": any(entry["nested"] for entry in entries),
            "references": sorted(set(REFERENCE_RE.findall(text or "")) - {name}),
            "scopes": sorted({entry["label"] for entry in entries}),
            "precedence_keys": sorted({entry["precedence_key"] for entry in entries}),
            "occurrences": sorted({(entry["tool"], entry["label"], entry["source"]) for entry in entries})}


def is_vendor(real_path: str, library: str = "local") -> bool:
    """A skill installed by a vendor rather than authored by the user."""
    return library == DESKTOP or any(marker in real_path for marker in VENDOR_MARKERS)


def demote_vendor_findings(findings: List[Dict[str, Any]], skills: List[Dict[str, Any]],
                           overlaps: Optional[List[Dict[str, Any]]] = None) -> None:
    """Vendor wording is not the user's bug, so it must not fail --strict.

    The matching overlap records are demoted too: leaving them at the old
    severity would let a JSON consumer filtering on overlaps[].severity
    disagree with the findings list about the same pair.
    """
    vendor_paths = {s["real_path"] for s in skills if is_vendor(s["real_path"], s.get("library", "local"))}
    for item in findings:
        if item["severity"] != "warning" or item["code"] not in QUALITY_CODES: continue
        # Names are not identities: a local skill can legitimately have the
        # same name as a Desktop or bundled skill. Pair findings therefore carry
        # an explicit provenance bit from overlap_report instead of consulting a
        # global set of vendor names.
        if item["path"] in vendor_paths or item.get("vendor_installed") is True:
            item["severity"] = "notice"
            item["message"] += " [vendor-installed]"
    for pair in overlaps or []:
        if pair["severity"] == "warning" and pair.get("vendor_installed") is True:
            pair["severity"] = "notice"


def build_report(args: argparse.Namespace, inventory_only: bool = False,
                 include_canonical: bool = False) -> Dict[str, Any]:
    selected = set(args.tool or TOOLS)
    entries: List[Dict[str, Any]] = []; findings: List[Dict[str, Any]] = []; locations = []
    home = Path(getattr(args, "home", None) or Path.home())
    gemini_contexts, gemini_errors = (gemini_skill_contexts(home, args.repo)
                                       if "gemini" in selected else ({}, {}))
    for tool in TOOLS:
        if tool not in selected: continue
        for raw in GLOBAL_PATHS[tool]:
            for root in expand_root(str(expand_for_home(raw, home))):
                locations.append({"path": str(root), "status": "present" if root.exists() else "not present"})
                records, problems = scan_root(root, tool, "global")
                entries.extend(records); findings.extend(problems)
    if "antigravity" in selected:
        for raw in ANTIGRAVITY_NON_PORTABLE:
            root = expand_for_home(raw, home); locations.append({"path": str(root), "status": "present" if root.exists() else "not present"})
            records, problems = scan_root(root, "antigravity", "non-portable")
            entries.extend(records); findings.extend(problems)
            if records: findings.append(finding("warning", "non_portable_path", "Antigravity skill path is non-portable", path=str(root)))
    for repo_raw in args.repo:
        repo = Path(repo_raw).expanduser()
        if not repo.exists():
            findings.append(finding("warning", "unreadable", "Repo is not present", path=str(repo))); continue
        repo_context = str(repo.resolve(strict=False))
        seen_roots = set()
        for root, tool, nested in project_roots(repo):
            if tool not in selected or (str(root), tool) in seen_roots: continue
            seen_roots.add((str(root), tool)); locations.append({"path": str(root), "status": "present" if root.exists() else "not present"})
            records, problems = scan_root(root, tool, "nested" if nested else "project", nested, repo_context)
            entries.extend(records); findings.extend(problems)
    # Gemini double link is a root-level condition, not a per-skill issue.
    gemini_roots = [expand_for_home(p, home) for p in GLOBAL_PATHS["gemini"]]
    if "gemini" in selected and len(gemini_roots) > 1 and all(p.exists() for p in gemini_roots):
        try:
            if gemini_roots[0].resolve() == gemini_roots[1].resolve():
                findings.append(finding("warning", "double_link", "Gemini user paths resolve to the same target", path=str(gemini_roots[0])))
        except OSError: pass
    # Everything above is scan-level; collapse duplicates before per-skill
    # findings are appended, so one dead link is reported once.
    findings[:] = dedupe_scan_findings(findings)
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for entry in entries: grouped[entry["real_path"]].append(entry)
    if include_canonical or (inventory_only and not args.tool):
        canonical, _ = paths_under(home / ".skills")
        for directory in canonical:
            if not directory.is_symlink():
                grouped.setdefault(str(directory.resolve()), [])
    if inventory_only and args.name and not args.pocket:
        grouped = {path: group for path, group in grouped.items() if Path(path).name == args.name}
    claude_overrides, claude_error = claude_skill_overrides(home) if "claude" in selected else ({}, None)
    codex_config, codex_error = codex_skill_config(home) if "codex" in selected else ({}, None)
    exclusions, antigravity_error = antigravity_exclusions(home) if "antigravity" in selected else (set(), None)
    if claude_error:
        findings.append(finding("warning", "config_error", "Cannot read Claude skillOverrides: %s" % claude_error,
                                path=str(home / ".claude/settings.json")))
    if codex_error:
        findings.append(finding("warning", "config_error", "Cannot read Codex skills.config: %s" % codex_error,
                                path=str(home / ".codex/config.toml")))
    if antigravity_error:
        findings.append(finding("warning", "config_error", "Cannot read Antigravity exclusions: %s" % antigravity_error,
                                path=str(home / ".gemini/config/skills.json")))
    for path, problem in sorted(gemini_errors.items()):
        findings.append(finding("warning", "config_error", "Cannot read Gemini skill settings: %s" % problem,
                                path=path))
    skills = [classify_skill(real, group, findings, claude_overrides, codex_config, gemini_contexts,
                             claude_config_valid=claude_error is None,
                             codex_config_valid=codex_error is None, antigravity_disabled=exclusions)
              for real, group in sorted(grouped.items())]
    config_path = Path(args.config).expanduser() if args.config else home / ".skill-audit.toml"
    config, config_error = parse_config(config_path)
    if config_error: findings.append(finding("warning", "config_error", "Cannot parse config: %s" % config_error, path=str(config_path)))
    config, config_problems = validated_config(config)
    if inventory_only:
        return {"skills": skills, "budget": budget_report(skills, config, findings)}
    for problem in config_problems:
        findings.append(finding("warning", "config_error", "Ignoring malformed config value: %s" % problem, path=str(config_path)))
    collisions = collision_report(skills, findings)
    dangling = reference_report(skills, findings)
    overlaps = overlap_report(skills, config, findings,
                              report_unmatched_suppress=not bool(args.tool))
    budget = budget_report(skills, config, findings)
    pocket = pocket_report(skills, config, findings, filtered=bool(args.tool))
    demote_vendor_findings(findings, skills, overlaps)
    recommendations = recommendations_for(findings)
    return {"meta": {"version": VERSION, "paths_verified": PATHS_VERIFIED,
                      "scan_timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
                      "locations_scanned": locations, "config": str(config_path), "config_present": config_path.exists()},
            "skills": skills, "findings": findings, "collisions": collisions, "overlaps": overlaps,
            "dangling_references": dangling,
            "budget": budget, "pocket_check": pocket, "recommendations": recommendations}


# Documented precedence, expressed as tiers. Lower number wins.
# "global" is a user-level install; "project"/"nested" live inside a repo.
# Enterprise (Claude) and extension/built-in (Gemini) are not discoverable from
# the filesystem paths this tool scans, so they never appear as a tier here.
# Keys are "<cupboard family>:<scope>". Lower rank wins.
#
# Claude: enterprise > personal > project. Enterprise is not filesystem-visible
# from the paths scanned here, so rank 1 is unused.
# Verified 2026-08-03 against code.claude.com/docs/en/skills: "When skills share
# the same name across levels, enterprise overrides personal, and personal
# overrides project." Note this is the OPPOSITE of Claude's *settings*
# precedence (where project beats user) — do not "fix" it to match settings.
# Plugin skills are namespaced plugin-name:skill-name and cannot collide, so
# they need no rank. Nested skills hold rank 3 alongside project skills, but a
# nested/project pair is NOT an unresolvable tie: re-verified 2026-08-04, the
# docs state a clashing nested skill stays available under a path-prefixed name
# ("apps/web/.claude/skills/deploy" -> /apps/web:deploy), so both load. The tie
# note says so rather than claiming no winner can be determined.
#
# Gemini: workspace > user > extension > built-in (documented rules).
# WITHIN a tier, .agents/skills beats .gemini/skills. Re-checked 2026-08-06: the
# vendor doc calls the two "aliases" and states no within-tier order, so this
# stays an observation, NOT a documented rule. The evidence is first-party
# runtime output rather than community report -- `gemini skills list --all`
# prints e.g. "Skill conflict detected: <name> from ~/.agents/skills/... is
# overriding the same skill from ~/.gemini/skills/...", naming the direction.
# Extension and built-in skills do not live in a scanned path, so they never
# rank here.
# "non-portable" is an Antigravity-only label and never reaches these tables.
PRECEDENCE = {
    "claude": {"claude:global": (2, "personal"),
               "claude:project": (3, "project"), "claude:nested": (3, "project")},
    "gemini": {"agents:project": (1, "workspace"), "agents:nested": (1, "workspace"),
               "gemini:project": (2, "workspace"), "gemini:nested": (2, "workspace"),
               "agents:global": (3, "user"), "gemini:global": (4, "user")},
}
PRECEDENCE_TEXT = {"claude": "enterprise > personal > project",
                   "claude-desktop": "separate account-synced library; names are unique server-side",
                   "gemini": "workspace > user > extension > built-in",
                   "codex": "no precedence rule; both entries can appear in the picker"}


def collision_winner(tool: str, group: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Resolve which occurrence of a duplicated name wins, for one tool."""
    eligible = [skill for skill in group
                if tool in skill["tools"] and skill.get("states", {}).get(tool) != "DISABLED"]
    if tool == "codex":
        if not eligible:
            return {"winner": None, "tier": None, "tied": [], "note": "not visible to this tool"}
        if len(eligible) == 1:
            return {"winner": eligible[0]["real_path"], "tier": "only enabled copy", "tied": [],
                    "note": ""}
        return {"winner": None, "tier": None, "tied": [s["real_path"] for s in eligible],
                "note": "Codex does not resolve collisions; the user picks."}
    ranked = []
    for skill in eligible:
        tiers = [PRECEDENCE[tool][key] for key in skill["precedence_keys"] if key in PRECEDENCE[tool]]
        # Defensive assertion, not a normal path: every root the scanner yields
        # carries a .claude/.agents/.gemini marker, so path_family always returns
        # a known family. This catches a future root added without a PRECEDENCE
        # entry, and refuses to guess rather than reporting a wrong winner.
        if not tiers and any(k.endswith((":global", ":project", ":nested")) for k in skill["precedence_keys"]):
            return {"winner": None, "tier": None, "tied": [s["real_path"] for s in group],
                    "note": "unrecognized skill root — precedence not determinable"}
        if tiers: ranked.append((min(tiers), skill))
    if not ranked:
        return {"winner": None, "tier": None, "tied": [], "note": "not visible to this tool"}
    best = min(rank for rank, _ in ranked)
    top = [skill for rank, skill in ranked if rank == best]
    if len(top) > 1:
        # A Claude project/nested pair is a documented coexistence, not a tie:
        # the nested copy stays available under a path-prefixed name, so saying
        # "no winner" would send you hunting for a conflict that does not exist.
        keys = {key for skill in top for key in skill["precedence_keys"]}
        if tool == "claude" and {"claude:project", "claude:nested"} <= keys:
            return {"winner": None, "tier": best[1], "tied": [s["real_path"] for s in top],
                    "note": "both load — the nested copy is namespaced <path>:<name>"}
        return {"winner": None, "tier": best[1], "tied": [s["real_path"] for s in top],
                "note": "same tier — winner not determinable from documented rules"}
    return {"winner": top[0]["real_path"], "tier": best[1], "tied": [], "note": ""}


def collision_report(skills: List[Dict[str, Any]], findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    # Grouped per library: a name in both the local library and the Desktop one
    # is the same skill synced two ways, not two skills fighting over a listing,
    # and no precedence rule relates them because they never meet.
    for skill in skills: by_name[(skill.get("library", "local"), skill["name"])].append(skill)
    results = []
    for (_, name), group in sorted(by_name.items()):
        if len(group) < 2: continue
        resolution = {tool: collision_winner(tool, group) for tool in ("claude", "gemini", "codex")}
        active_tools = [tool for tool in ("claude", "gemini", "codex")
                        if sum(1 for skill in group
                               if tool in skill["tools"]
                               and skill.get("states", {}).get(tool) != "DISABLED") > 1]
        results.append({"name": name,
                        "occurrences": [{"path": s["real_path"], "scopes": s["scopes"],
                                         "precedence_keys": s["precedence_keys"], "tools": s["tools"],
                                         "states": s.get("states", {})} for s in group],
                        "paths": [s["real_path"] for s in group],
                        "resolution": resolution, "precedence": PRECEDENCE_TEXT,
                        "active_tools": active_tools})
        if active_tools:
            findings.append(finding("warning", "name_collision",
                                    "Multiple enabled distinct skills share this name", name))
        else:
            findings.append(finding("notice", "name_collision",
                                    "Multiple distinct skills share this name, but no selected host exposes both",
                                    name))
    return results


def overlap_report(skills: List[Dict[str, Any]], config: Dict[str, Any], findings: List[Dict[str, Any]],
                   report_unmatched_suppress: bool = True) -> List[Dict[str, Any]]:
    owners = set((config.get("ownership") or {}).values())
    # A pair entry is split on the " / " separator the labels are printed with,
    # not on any slash: a label is a real path when two skills share a name, and
    # splitting on the first slash turned "/home/dup / /repo/dup" into nonsense
    # that silently matched nothing.
    suppressed_pairs, suppressed_names = set(), set()
    for entry in (config.get("overlap") or {}).get("suppress", []):
        entry = entry.strip()
        if not entry: continue
        if PAIR_SEPARATOR in entry:
            suppressed_pairs.add(tuple(sorted(part.strip() for part in entry.split(PAIR_SEPARATOR, 1))))
        else:
            suppressed_names.add(entry)
    used_pairs, used_names = set(), set()
    results = []
    for index, first in enumerate(skills):
        for second in skills[index + 1:]:
            # Two skills that are never offered to the same model at the same
            # time cannot shadow each other, whatever they share.
            if first.get("library", "local") != second.get("library", "local"): continue
            shared = sorted(description_tokens(first["description"]) & description_tokens(second["description"]))
            phrases = sorted(quoted_phrases(first["description"]) & quoted_phrases(second["description"]))
            shadows = phrase_shadows(first["description"], second["description"])
            count = len(shared)
            if count <= 2 and not phrases and not shadows: continue
            first_states = first.get("states") or {t: "POCKET" for t in TOOLS}
            second_states = second.get("states") or {t: "POCKET" for t in TOOLS}
            both_pocket = any(first_states.get(t) == "POCKET" and second_states.get(t) == "POCKET" for t in TOOLS)
            if both_pocket:
                severity = "warning" if count >= 5 or phrases else "notice"
                if severity == "notice" and first["name"] not in owners and second["name"] not in owners: severity = "warning"
            else:
                severity = "notice"
            bounded = reciprocal_boundary(first, second)
            if bounded:
                # A named two-way decline is evidence that the shared language
                # is a deliberate handoff. Keep it visible for human review,
                # but do not fail strict as though ownership were unresolved.
                severity = "notice"
            # Two copies of one name are a real pair; label them by path so the
            # output is not the useless "brand-voice / brand-voice".
            if first["name"] == second["name"]:
                labels = [first["real_path"], second["real_path"]]
            else:
                labels = [first["name"], second["name"]]

            matched_pairs = {key for key in (tuple(sorted([first["name"], second["name"]])), tuple(sorted(labels)))
                             if key in suppressed_pairs}
            matched_names = {name for name in (first["name"], second["name"]) if name in suppressed_names}
            used_pairs |= matched_pairs
            used_names |= matched_names
            is_suppressed = bool(matched_pairs or matched_names)

            vendor_pair = (is_vendor(first.get("real_path", ""), first.get("library", "local"))
                           and is_vendor(second.get("real_path", ""), second.get("library", "local")))
            item = {"skills": [first["name"], second["name"]], "labels": labels, "shared_terms": shared,
                    "shared_term_count": count, "shared_quoted_phrases": phrases, "severity": severity,
                    "shadowed_phrases": shadows, "suppressed": is_suppressed,
                    "vendor_installed": vendor_pair, "reciprocal_boundary": bounded}
            results.append(item)
            if not is_suppressed:
                if count > 2 or phrases:
                    overlap_finding = finding(severity, "overlap",
                                              "These two may overlap — read them (shared terms: %d)" % count,
                                              PAIR_SEPARATOR.join(labels))
                    overlap_finding["vendor_installed"] = vendor_pair
                    findings.append(overlap_finding)
                for shorter, longer in shadows:
                    findings.append(finding("notice", "intent_shadow",
                                            "Trigger '%s' is contained in '%s' — read both (routing is the model's call, not a rule)" % (shorter, longer),
                                            PAIR_SEPARATOR.join(labels)))
    # A mute list that can rot invisibly is worse than no mute list: a renamed
    # skill or a typo would otherwise stop suppressing and never say so.
    if report_unmatched_suppress:
        stale = sorted(PAIR_SEPARATOR.join(pair) for pair in suppressed_pairs - used_pairs)
        stale += sorted(suppressed_names - used_names)
        for entry in stale:
            findings.append(finding("warning", "suppress_unmatched", "Config suppresses an overlap that was not detected", entry))
    return results


def reference_report(skills: List[Dict[str, Any]], findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Skill bodies that point at a SKILL.md no longer in the scanned library.

    A rename or a delete rots these silently. Only missing targets are reported:
    a reference to a SHELF skill is the correct pattern, not a fault — explicit
    invocation is exactly what a shelved skill is for.
    """
    known = {skill["name"] for skill in skills}
    dangling = []
    for skill in skills:
        for target in skill["references"]:
            if target in known: continue
            dangling.append({"skill": skill["name"], "missing": target})
            findings.append(finding("warning", "dangling_reference",
                                    "Body references skills/%s/SKILL.md, which is not in the scanned library" % target,
                                    skill["name"], skill["real_path"]))
    return dangling


def phrase_shadows(one: str, other: str) -> List[List[str]]:
    """Quoted trigger phrases where one is a whole-word slice of the other.

    A hint, not a verdict: the shorter trigger covers every request the longer
    one names, so the pair is worth reading. Which skill actually gets picked is
    the model's call over both full descriptions and the surrounding context —
    this tool does not verify triggering, so containment cannot show that either
    skill is unreachable. Single-word phrases are excluded: they match far too
    much to say anything.
    """
    first, second = quoted_phrases(one), quoted_phrases(other)
    pairs = [(a, b) for a in first for b in second] + [(a, b) for a in second for b in first]
    return [list(pair) for pair in sorted({
        (shorter, longer) for shorter, longer in pairs
        if shorter != longer and len(shorter.split()) >= 2 and " %s " % shorter in " %s " % longer})]


def budget_report(skills: List[Dict[str, Any]], config: Dict[str, Any], findings: List[Dict[str, Any]]) -> Dict[str, Any]:
    window = int((config.get("budget") or {}).get("context_window", CONTEXT_WINDOW_DEFAULT))
    result = {"context_window": window, "claude": {"total": 0, "limit": int(window * CLAUDE_BUDGET_FRACTION), "pocket_skills": 0},
              "codex": {"total": 0, "limit": min(8000, int(window * CODEX_BUDGET_FRACTION)), "pocket_skills": 0},
              # Counted but not judged: no published listing budget exists for
              # Gemini or Desktop, and inventing a limit would manufacture a
              # pass/fail the vendor never stated. The total is the useful part.
              "gemini": {"total": 0, "limit": None, "pocket_skills": 0, "status": "not measured"},
              DESKTOP: {"total": 0, "limit": None, "pocket_skills": 0, "status": "not measured"},
              "excluded_unknown": 0}
    for skill in skills:
        # Each tool's budget counts only what that tool can see. A skill being
        # UNKNOWN in another host says nothing about this tool's listing.
        for tool in ("claude", "codex", "gemini", DESKTOP):
            if skill["states"].get(tool) == "POCKET":
                visible_description = skill.get("listing_descriptions", {}).get(tool, skill["description"])
                chars = len(skill["name"]) + len(visible_description)
                result[tool]["total"] += chars
                result[tool]["pocket_skills"] += 1
        # Excluded entirely: no tool with a readable invocation mode can see it.
        if not {"claude", "codex", "gemini", DESKTOP} & set(skill["states"]) and "UNKNOWN" in skill["states"].values():
            result["excluded_unknown"] += 1
        claude_chars = len(skill["name"]) + len(skill.get("listing_descriptions", {}).get("claude", skill["description"]))
        if skill["states"].get("claude") == "POCKET" and claude_chars > CLAUDE_ENTRY_CAP:
            findings.append(finding("warning", "entry_cap_exceeded", "Claude listing entry exceeds %d characters" % CLAUDE_ENTRY_CAP, skill["name"], skill["real_path"]))
    for tool in ("claude", "codex"):
        result[tool]["status"] = "over" if result[tool]["total"] > result[tool]["limit"] else "pass"
        if result[tool]["status"] == "over": findings.append(finding("warning", "budget_exceeded", "%s pocket listing budget is over" % tool.title()))
    return result


def pocket_report(skills: List[Dict[str, Any]], config: Dict[str, Any], findings: List[Dict[str, Any]],
                  filtered: bool = False) -> Dict[str, Any]:
    intended = set((config.get("pocket") or {}).get("skills", []))
    # The audit-wide rule: pocket in ANY tool counts as pocket, because one
    # tool auto-invoking it is enough to cost you context and surprise you.
    # Per-tool disagreement is reported separately as mode_disagreement.
    # Judged per library. This config cannot turn a Claude Desktop skill off —
    # that switch lives in the app — so a name is measured against it only when
    # a LOCAL copy is pocket. Keying on the name alone reported 15 Desktop
    # skills as drift no edit to this file could ever resolve, including names
    # like brand-voice whose local copy is correctly shelved.
    pocket_in = lambda group: {s["name"] for s in group if "POCKET" in s["states"].values()}
    local_skills = [s for s in skills if s.get("library", "local") != DESKTOP]
    actual = pocket_in(local_skills)
    desktop_pocket = sorted(pocket_in([s for s in skills if s.get("library") == DESKTOP]))
    # Counted by distinct name, matching the rule above. Summing the per-library
    # lists instead counted a name synced to both libraries twice.
    pocket_count = len(pocket_in(skills))
    # Union the scopes: when two distinct skills share a name, a dict
    # comprehension keeps only the last, so a name that is global in one copy
    # and project in another could lose its global scope and escape the check.
    by_name_scopes: Dict[str, Set[str]] = defaultdict(set)
    for skill in skills: by_name_scopes[skill["name"]] |= set(skill["scopes"])
    rule = "a skill counts as pocket if it is POCKET in at least one tool that can see it"
    if not intended:
        if pocket_count > 5: findings.append(finding("warning", "pocket_count", "More than five pocket skills and no config is present"))
        return {"configured": False, "rule": rule, "pocket_count": pocket_count, "correct": [],
                "intended_shelf_but_pocket": [], "intended_pocket_but_shelf": [], "project_pocket": [],
                "intended_mode_unknown": [], "intended_not_visible": [],
                "intended_selected_nonpocket": [],
                "desktop_pocket": desktop_pocket}
    # A repo's own skills are not governed by a global pocket list, so comparing
    # them against it produced false "intended shelf" hits. They are counted and
    # listed, just not measured against the config.
    project_pocket = sorted(name for name in actual
                            if not {"global", "non-portable"} & set(by_name_scopes.get(name, set())))
    actual = actual - set(project_pocket)
    rule += "; the config comparison covers global-scope skills only"
    rule += "; Claude Desktop's library is counted but not measured against it"
    if filtered:
        rule += ("; configured names absent or non-pocket in the selected tools are not judged "
                 "missing/shelved because an excluded host may satisfy the any-tool intent")
    # A configured name with no skill on disk is a stale config or a typo, not
    # a flag added by mistake. Reporting it as the latter sends you hunting for
    # a file that is not there.
    governed_skills = [s for s in local_skills
                       if {"global", "non-portable"} & set(s.get("scopes", []))]
    known = {s["name"] for s in governed_skills}
    known_nonpocket = {s["name"] for s in governed_skills
                       if any(state in ("SHELF", "DISABLED") for state in s["states"].values())}
    correct = sorted(intended & actual)
    shelf_but_pocket = sorted(actual - intended)
    selected_nonpocket = sorted((intended - actual) & known_nonpocket) if filtered else []
    pocket_but_shelf = [] if filtered else sorted((intended - actual) & known_nonpocket)
    mode_unknown = sorted(((intended - actual) & known) - known_nonpocket)
    not_visible = sorted(intended - known) if filtered else []
    missing = [] if filtered else sorted(intended - known)
    for name in shelf_but_pocket: findings.append(finding("warning", "intended_shelf_pocket", "Intended shelf skill is actually pocket", name))
    for name in pocket_but_shelf:
        findings.append(finding("warning", "intended_pocket_shelf",
                                "Intended pocket skill is SHELF or DISABLED", name))
    for name in missing: findings.append(finding("warning", "intended_missing", "Config lists a pocket skill that is not installed", name))
    return {"configured": True, "rule": rule,
            "pocket_count": pocket_count, "correct": correct,
            "intended_shelf_but_pocket": shelf_but_pocket, "intended_pocket_but_shelf": pocket_but_shelf,
            "intended_mode_unknown": mode_unknown, "intended_not_visible": not_visible,
            "intended_selected_nonpocket": selected_nonpocket,
            "intended_but_not_installed": missing,
            "project_pocket": project_pocket,
            "desktop_pocket": desktop_pocket}


def recommendations_for(findings: List[Dict[str, Any]]) -> List[str]:
    """Group by issue, then name who is affected.

    Deduping on the message alone hid distinct skills behind one line — two
    skills missing a description reported as a single recommendation.
    """
    rank = {"error": 0, "warning": 1, "notice": 2}
    groups: Dict[Tuple[int, str, str], List[str]] = {}
    for item in findings:
        key = (rank[item["severity"]], item["code"], item["message"])
        subjects = groups.setdefault(key, [])
        subject = item["skill"] or item["path"]
        if subject and subject not in subjects: subjects.append(subject)
    lines = []
    for (_, _, message), subjects in sorted(groups.items()):
        if not subjects:
            lines.append(message); continue
        shown = ", ".join(subjects[:5])
        if len(subjects) > 5: shown += " (+%d more)" % (len(subjects) - 5)
        lines.append("%s — %d affected: %s" % (message, len(subjects), shown))
    return lines


def lines_for(report: Dict[str, Any], quiet: bool = False) -> List[str]:
    meta, skills, findings = report["meta"], report["skills"], report["findings"]
    def section(title: str, lines: List[str]) -> List[str]: return ["\n" + title, "-" * len(title)] + (lines or ["none found"])
    lines = ["skill-audit %s | paths verified %s" % (meta["version"], meta["paths_verified"])]
    summary = ["%d unique skills; %d pocket in at least one tool; %d discovered entries; %d locations scanned" % (len(skills), report["pocket_check"]["pocket_count"], sum(len(s["reachable_from"]) for s in skills), len(meta["locations_scanned"])),
               "config: %s" % (meta["config"] if meta["config_present"] else "not present; using defaults")]
    summary.extend("%s: %s" % (item["status"], item["path"]) for item in meta["locations_scanned"])
    lines += section("Summary", summary)
    if not quiet:
        inventory = ["%-24s %-20s %4d lines | %s | %s" % (s["name"], "/".join(s["tools"]), s["line_count"], ", ".join("%s=%s" % pair for pair in sorted(s["states"].items())), s["real_path"]) for s in skills]
        lines += section("Inventory", inventory)
    # A finding may carry a skill, a path, or both. Printing only the path left
    # config-level warnings anonymous ("Intended shelf skill is actually pocket"
    # five times, no names).
    def subject(f: Dict[str, Any]) -> str:
        parts = [part for part in (f["skill"], f["path"]) if part]
        return (" — " + " @ ".join(parts)) if parts else ""
    for title, level in (("Errors", "error"), ("Warnings", "warning"), ("Notices", "notice")):
        values = ["[%s] %s%s" % (f["code"], f["message"], subject(f)) for f in findings if f["severity"] == level]
        lines += section(title, values)
    # --quiet skips inventory, budget, and pocket check only (brief 8b).
    # Collisions and overlaps are findings-shaped, so they survive quiet mode.
    collisions = []
    for item in report["collisions"]:
        collisions.append("%s — %d copies:" % (item["name"], len(item["occurrences"])))
        # Print precedence keys, not scopes: two copies can share a scope and
        # still resolve differently (Gemini's .agents-over-.gemini preference),
        # and "[global] / [global]" cannot explain the winner below.
        collisions.extend("    %s [%s]" % (occurrence["path"], "/".join(occurrence["precedence_keys"])) for occurrence in item["occurrences"])
        for tool in ("claude", "gemini", "codex"):
            resolution = item["resolution"][tool]
            if resolution["winner"]:
                if resolution["tier"] == "only enabled copy":
                    verdict = "%s is the only enabled copy" % resolution["winner"]
                else:
                    verdict = "%s wins (%s tier)" % (resolution["winner"], resolution["tier"])
            else:
                verdict = resolution["note"] or "no winner"
            collisions.append("    %-8s %s" % (tool + ":", verdict))
    lines += section("Name collisions", collisions)
    # A silently shorter section reads as "no overlaps", which is the one thing
    # a mute list must never be able to imply.
    overlaps = []
    for item in report["overlaps"]:
        if item.get("suppressed"): continue
        overlaps.append("%s: %d shared distinctive terms (heuristic — read both files)" % (PAIR_SEPARATOR.join(item["labels"]), item["shared_term_count"]))
        overlaps.extend("    trigger '%s' is contained in '%s' (heuristic — read both files)" % (shorter, longer)
                        for shorter, longer in item.get("shadowed_phrases", []))
    muted = sum(1 for o in report["overlaps"] if o.get("suppressed"))
    if muted: overlaps.append("%d suppressed by config" % muted)
    lines += section("Overlap candidates", overlaps)
    if not quiet:
        budget = report["budget"]
        lines += section("Budget", [
            "Claude: %(total)d/%(limit)d chars across %(pocket_skills)d pocket skills (%(status)s)" % budget["claude"],
            "Codex:  %(total)d/%(limit)d chars across %(pocket_skills)d pocket skills (%(status)s)" % budget["codex"],
            "Gemini: %(total)d chars across %(pocket_skills)d enabled skills (%(status)s — no published limit)" % budget["gemini"],
            "Desktop: %(total)d chars across %(pocket_skills)d enabled skills (%(status)s — no published limit)" % budget[DESKTOP],
            "%d skills excluded: only Antigravity can see them, and its mode is UNKNOWN" % budget["excluded_unknown"]])
        pocket = report["pocket_check"]
        lines += section("Pocket check", ["rule: %s" % pocket["rule"],
                                          "(this is deliberately broader than the per-tool budgets above)",
                                          "pocket count: %d" % pocket["pocket_count"],
                                          "correct: %s" % ", ".join(pocket["correct"]),
                                          "intended shelf but pocket: %s" % ", ".join(pocket["intended_shelf_but_pocket"]),
                                          "intended pocket but shelf/disabled: %s" % ", ".join(pocket["intended_pocket_but_shelf"]),
                                          "installed but selected-tool mode unknown: %s" % ", ".join(pocket.get("intended_mode_unknown", [])),
                                          "configured pocket, but non-pocket in selected tools (not judged): %s" % ", ".join(pocket.get("intended_selected_nonpocket", [])),
                                          "configured but not visible to selected tools: %s" % ", ".join(pocket.get("intended_not_visible", [])),
                                          "in config but not installed: %s" % ", ".join(pocket.get("intended_but_not_installed", [])),
                                          "project-scope pocket (not measured against config): %s" % ", ".join(pocket.get("project_pocket", [])),
                                          "Claude Desktop pocket (managed in the app, not this config): %s" % ", ".join(pocket.get("desktop_pocket", []))])
    if quiet:
        # The brief's rule is that a section never vanishes silently, because a
        # missing one reads as a bug. Naming the suppression keeps that true.
        lines += ["\nInventory, Budget, Pocket check", "-" * 30, "suppressed by --quiet (exit code is unaffected)"]
    lines += section("Recommended actions", ["%d. %s" % (i + 1, item) for i, item in enumerate(report["recommendations"])])
    lines += ["\nPath note: these paths moved recently. Re-verify quarterly; Antigravity documents ~/.gemini/config/skills globally and .agents/skills in a workspace; legacy ~/.gemini/antigravity*/skills paths are scanned as non-portable."]
    return lines


def gh_escape(value: str, data: bool = False) -> str:
    for old, new in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        value = value.replace(old, new)
    return value if data else value.replace(":", "%3A").replace(",", "%2C")


def github_lines(report: Dict[str, Any]) -> List[str]:
    """One GitHub workflow command per finding, for inline PR annotations.

    Severities match GitHub's own error/warning/notice, so no mapping is needed.
    """
    lines = []
    for item in report["findings"]:
        path = item["path"]
        # A skill finding carries the skill directory; annotate its SKILL.md.
        if path and Path(path).is_dir(): path = str(Path(path) / "SKILL.md")
        if path:
            try: path = str(Path(path).resolve().relative_to(Path.cwd()))
            except (ValueError, OSError): pass  # outside the workspace: absolute is the best we have
        properties = ["file=" + gh_escape(path)] if path else []
        if item["line"]: properties.append("line=%d" % item["line"])
        properties.append("title=" + gh_escape("skill-audit %s: %s" % (item["code"], item["skill"] or "library")))
        lines.append("::%s %s::%s" % (item["severity"], ",".join(properties), gh_escape(item["message"], data=True)))
    return lines


def markdown_for(report: Dict[str, Any]) -> str:
    return "# skill-audit report\n\n```text\n%s\n```\n" % "\n".join(lines_for(report))


MANAGEMENT_COMMANDS = ("list", "install", "mode", "archive", "pack")
LOCAL_TOOLS = ("claude", "codex", "gemini", "antigravity")


def checked_name(name: str) -> str:
    if len(name) > 64 or not SKILL_NAME_RE.fullmatch(name):
        raise ValueError("invalid skill name: %s" % name)
    return name


def entry_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def bundle_files(root: Path) -> List[Path]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("expected a real skill directory: %s" % root)
    files = []
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        if path.name == ".git" or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError("unsafe bundle entry: %s" % path)
        if stat.S_ISREG(mode) and path.name != ".DS_Store":
            files.append(path)
    return files


def validate_bundle(root: Path) -> None:
    skill_file = root / "SKILL.md"
    if skill_file not in bundle_files(root):
        raise ValueError("missing SKILL.md: %s" % root)
    data, malformed, _ = parse_frontmatter(skill_file.read_text(encoding="utf-8"))
    if malformed:
        field, line = malformed[0]
        raise ValueError("invalid frontmatter field %s at %s:%d" % (field, skill_file, line))
    if not data or data.get("name") != root.name:
        raise ValueError("frontmatter name must match the folder name: %s" % root.name)
    findings: List[Dict[str, Any]] = []
    classify_skill(str(root), [], findings)
    errors = [item["message"] for item in findings if item["severity"] == "error"]
    if errors:
        raise ValueError(errors[0])


def managed_root(home: Path, directory: str) -> Path:
    root = home / directory
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError("expected a real directory: %s" % root)
    root.mkdir(exist_ok=True)
    return root


@contextmanager
def library_lock(home: Path):
    import fcntl

    root = managed_root(home, ".skills")
    # Serialize writes from this command. O_NOFOLLOW keeps a pre-existing
    # symlink from redirecting the lock outside the personal library.
    descriptor = os.open(root / ".skill-audit.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("invalid skill library lock")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield root


def discovery_links(home: Path, skill: Path) -> Tuple[List[Path], List[Path], List[Path]]:
    primary = {expand_for_home(GLOBAL_PATHS[tool][0], home).resolve()
               for tool in ("claude", "codex", "antigravity")}
    if any(not root.is_relative_to(home) or root.is_relative_to(skill.parent) or
           root.is_relative_to(home / ".skill-backups") for root in primary):
        raise ValueError("discovery folder resolves outside the supported home layout")
    roots = {expand_for_home(raw, home).resolve() for tool in LOCAL_TOOLS for raw in GLOBAL_PATHS[tool]}
    roots.update(expand_for_home(raw, home).resolve() for raw in ANTIGRAVITY_NON_PORTABLE)
    owned, conflicts = set(), set()
    for root in sorted(roots):
        if root == Path("/etc/codex/skills") and home != Path.home().resolve():
            continue
        discovered, broken = paths_under(root)
        for entry in {root / skill.name, *discovered, *broken}:
            if entry.name != skill.name or not entry_exists(entry):
                continue
            if entry.is_symlink() and entry.is_relative_to(home) and entry.resolve() == skill:
                owned.add(entry)
            else:
                conflicts.add(entry)
    missing = sorted(root / skill.name for root in primary if root / skill.name not in owned)
    return sorted(owned), missing, sorted(conflicts)


def set_yaml_boolean(lines: List[str], key: str, indent: str, value: bool, newline: str) -> None:
    matches = [index for index, line in enumerate(lines) if line.startswith(indent + key + ":")]
    if len(matches) > 1:
        raise ValueError("duplicate YAML field: %s" % key)
    if matches:
        index = matches[0]
        old = lines[index].split(":", 1)[1].strip()
        scalar, separator, comment = old.partition(" #")
        if bool_value(scalar.strip("\"'")) is None:
            raise ValueError("expected a boolean YAML field: %s" % key)
        if scalar == str(value).lower():
            return
        lines[index] = "%s%s: %s%s%s%s" % (indent, key, str(value).lower(), separator, comment, newline)
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += newline
        lines.append("%s%s: %s%s" % (indent, key, str(value).lower(), newline))


def bundle_mode(root: Path, claude_shelf: bool, codex_shelf: bool) -> bool:
    skill = root / "SKILL.md"
    original = skill.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in original else "\n"
    lines = original.splitlines(keepends=True)
    end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    header = lines[1:end]
    set_yaml_boolean(header, "disable-model-invocation", "", claude_shelf, newline)
    markdown = "".join(lines[:1] + header + lines[end:])

    policy = root / "agents/openai.yaml"
    existing = policy.read_bytes().decode("utf-8") if policy.exists() else ""
    newline = "\r\n" if "\r\n" in existing else "\n"
    lines = existing.splitlines(keepends=True)
    # Preserve optional document markers around the editable policy body.
    tail = []
    if lines and lines[0].strip() == "---":
        end = next((index for index in range(1, len(lines)) if lines[index].strip() in ("---", "...")), len(lines))
        lines, tail = lines[:end], lines[end:]
    sections = [index for index, line in enumerate(lines) if line.startswith("policy:")]
    if len(sections) > 1:
        raise ValueError("multiple policy sections in %s" % policy)
    if sections:
        start = sections[0]
        value = lines[start].partition(":")[2].strip()
        if value and not value.startswith("#"):
            raise ValueError("expected a block policy in %s" % policy)
        end = next((i for i in range(start + 1, len(lines))
                    if lines[i].strip() and not lines[i][0].isspace()), len(lines))
        block = lines[start + 1:end]
        indent = next((line[:len(line) - len(line.lstrip())] for line in block
                       if line.strip() and not line.lstrip().startswith("#")), "  ")
        if not indent or not set(indent) <= {" "}:
            raise ValueError("expected a space-indented policy in %s" % policy)
        if not lines[start].endswith("\n"):
            lines[start] += newline
        set_yaml_boolean(block, "allow_implicit_invocation", indent, not codex_shelf, newline)
        lines[start + 1:end] = block
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += newline
        lines.extend(["policy:" + newline, "  allow_implicit_invocation: %s%s" % (str(not codex_shelf).lower(), newline)])
    updated = "".join(lines + tail)
    if markdown != original:
        skill.write_bytes(markdown.encode())
    if updated != existing:
        policy.parent.mkdir(exist_ok=True)
        policy.write_bytes(updated.encode())
    return markdown != original or updated != existing


def gemini_update(home: Path, name: str, desired: Optional[str]):
    if desired is None:
        return None
    path = home / ".gemini/settings.json"
    if path.is_symlink() or not path.parent.resolve().is_relative_to(home):
        raise ValueError("unsafe Gemini settings path: %s" % path)
    _, error = gemini_settings_layer(path)
    if error:
        raise ValueError("invalid Gemini settings: %s" % error)
    before = path.read_bytes() if path.exists() else None
    settings = json.loads(before) if before is not None else {}
    skills = settings.setdefault("skills", {})
    disabled = skills.get("disabled", [])
    if (name in disabled) == (desired == "off"):
        return None
    skills["disabled"] = [entry for entry in disabled if entry != name]
    if desired == "off":
        skills["disabled"].append(name)
    return path, before, (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode()


def write_settings(change) -> None:
    if change is None:
        return
    path, before, after = change
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".skill-audit-", dir=path.parent) as temporary:
        staged = Path(temporary) / path.name
        staged.write_bytes(after)
        staged.chmod(path.stat().st_mode & 0o777 if before is not None else 0o600)
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != before:
            raise ValueError("Settings changed during operation: %s" % path)
        staged.replace(path)


def backup_path(home: Path, name: str) -> Path:
    root = managed_root(home, ".skill-backups") / name
    if root.is_symlink():
        raise ValueError("unsafe backup path: %s" % root)
    root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-"),
                                 dir=root)) / name


def put_bundle(staged: Path, destination: Path, links: List[Path],
               backup: Optional[Path], settings) -> None:
    created = []
    previous_moved = installed = False
    try:
        if backup:
            destination.rename(backup)
            previous_moved = True
        if entry_exists(destination):
            raise ValueError("skill appeared during install: %s" % destination)
        staged.rename(destination)
        installed = True
        for link in links:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(destination, target_is_directory=True)
            created.append(link)
        write_settings(settings)
    except BaseException:
        for link in reversed(created):
            link.unlink()
        if installed:
            destination.rename(staged)
        if previous_moved:
            backup.rename(destination)
        raise


def manage_bundle(args: argparse.Namespace, home: Path, *, connect: bool = True,
                  baseline: Optional[bytes] = None) -> Tuple[str, Optional[Path]]:
    source = None
    if args.command == "install":
        source = Path(args.source).expanduser().absolute()
        if source.name == "SKILL.md":
            source = source.parent
        name = checked_name(source.name)
        validate_bundle(source)
    else:
        name = checked_name(args.name)
    with library_lock(home) as root:
        destination = root / name
        exists = entry_exists(destination)
        if exists and (destination.is_symlink() or not destination.is_dir()):
            raise ValueError("expected a canonical personal bundle: %s" % destination)
        if not source and not exists:
            raise ValueError("no canonical personal bundle: %s" % destination)
        if baseline is not None and (not exists or
                                     (destination / "SKILL.md").read_bytes() != baseline):
            raise ValueError("the installed skill changed after this draft was opened")
        if source and exists and not args.replace:
            raise ValueError("skill already exists: %s (use install --replace to back up and update)" % destination)
        owned, missing, conflicts = discovery_links(home, destination)
        if args.command == "archive":
            previous = backup_path(home, name)
            removed = []
            try:
                for link in owned:
                    removed.append((link, link.readlink()))
                    link.unlink()
                destination.rename(previous)
            except BaseException:
                for link, target in removed:
                    if not entry_exists(link):
                        link.symlink_to(target, target_is_directory=True)
                raise
            return name, previous
        if source and connect and conflicts:
            raise ValueError("existing discovery entry: %s" % conflicts[0])

        if exists and source:
            bundle_files(destination)
        elif exists:
            validate_bundle(destination)
        mode = args.mode
        restored = source and source.resolve().is_relative_to(home / ".skill-backups" / name)
        routing_source = destination if exists else (source if restored else None)
        if routing_source is None and mode is None:
            config, error = parse_config(home / ".skill-audit.toml")
            if error:
                print("skill-audit: using shelf mode because the audit config could not be read", file=sys.stderr)
            config, _ = validated_config(config)
            mode = "pocket" if name in config.get("pocket", {}).get("skills", []) else "shelf"
        if mode is not None:
            claude_shelf = codex_shelf = mode == "shelf"
        else:
            routing = classify_skill(str(routing_source), [{"tool": tool, "source": str(routing_source),
                                                            "label": "global", "nested": False,
                                                            "precedence_key": "personal:global"}
                                                           for tool in ("claude", "codex")], [])
            claude_shelf = routing["states"]["claude"] == "SHELF"
            codex_shelf = routing["states"]["codex"] == "SHELF"
        settings = gemini_update(home, name, args.gemini)
        backups = managed_root(home, ".skill-backups")
        with tempfile.TemporaryDirectory(prefix=".skill-audit-", dir=backups) as temporary:
            staged = Path(temporary) / name
            for bundle in (destination if exists else None, source):
                if bundle:
                    shutil.copytree(bundle, staged, dirs_exist_ok=True, symlinks=True,
                                    ignore=shutil.ignore_patterns(".DS_Store"))
            validate_bundle(staged)
            changed = bundle_mode(staged, claude_shelf, codex_shelf)
            validate_bundle(staged)
            if not source and not changed:
                write_settings(settings)
                return name, None
            previous = backup_path(home, name) if exists else None
            put_bundle(staged, destination, missing if source and connect else [], previous, settings)
            return name, previous


def pack_bundle(home: Path, name: str, output: Optional[str]) -> Path:
    source = home / ".skills" / checked_name(name)
    path = Path(output or (name + ".zip")).expanduser().absolute()
    with library_lock(home):
        validate_bundle(source)
        with tempfile.TemporaryDirectory(prefix=".skill-audit-", dir=path.parent) as temporary:
            staged = Path(temporary) / path.name
            with zipfile.ZipFile(staged, "x", compression=zipfile.ZIP_DEFLATED) as archive:
                for file in bundle_files(source):
                    if file.relative_to(source).as_posix() != "agents/openai.yaml":
                        archive.write(file, Path(name) / file.relative_to(source))
            os.link(staged, path)
    return path


def state_line(skill: Dict[str, Any]) -> str:
    states = "  ".join("%s %s" % pair for pair in sorted(skill["states"].items()))
    return "%s  %s" % (skill["name"], states or "UNLINKED")


def listing_size(skill: Dict[str, Any]) -> int:
    return sum(len(skill["name"]) + len(skill["listing_descriptions"][tool])
               for tool, state in skill["states"].items() if state == "POCKET")


def management_main(argv: List[str], home: Path) -> int:
    arg = argparse.ArgumentParser(prog="skill-audit")
    commands = arg.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("list", help="show installed names and host modes")
    inventory.add_argument("name", nargs="?")
    inventory.add_argument("--tool", choices=TOOLS, action="append")
    inventory.add_argument("--repo", action="append", default=[])
    inventory.add_argument("--pocket", action="store_true", help="show automatic skills and listing sizes")
    inventory.add_argument("--limit", type=int, help="show up to this many inventory rows")
    inventory.add_argument("--managed", action="store_true", help="show bundles in the canonical personal library")
    install = commands.add_parser("install", help="install a local skill bundle")
    install.add_argument("source", help="skill directory or its SKILL.md")
    install.add_argument("--replace", action="store_true", help="back up and update an existing bundle")
    install.add_argument("--mode", choices=("shelf", "pocket"))
    mode = commands.add_parser("mode", help="change Claude Code and Codex invocation mode")
    mode.add_argument("name")
    mode.add_argument("mode", choices=("shelf", "pocket"))
    for command in (install, mode):
        command.add_argument("--gemini", choices=("on", "off"), help="change Gemini's user setting for this skill")
    archive = commands.add_parser("archive", help="retire a local bundle with a recoverable backup")
    archive.add_argument("name")
    pack = commands.add_parser("pack", help="prepare a ZIP for private Claude account upload")
    pack.add_argument("name")
    pack.add_argument("output", nargs="?")
    args = arg.parse_args(argv)
    try:
        if args.command == "pack":
            print(pack_bundle(home, args.name, args.output))
            return 0
        if args.command != "list":
            args.name, previous = manage_bundle(args, home)
            if args.command == "archive":
                print("Archived at %s" % previous)
                return 0
            args.tool, args.repo, args.pocket, args.limit, args.managed = None, [], False, None, True
            if previous:
                print("Backup: %s" % previous)
        if args.limit is not None and args.limit < 1:
            raise ValueError("--limit must be at least 1")
        args.home, args.config = home, None
        report = build_report(args, inventory_only=True)
        matches = [skill for skill in report["skills"] if not args.name or skill["name"] == args.name]
        if args.managed:
            matches = [skill for skill in matches if Path(skill["real_path"]).is_relative_to(home / ".skills")]
        if args.pocket:
            matches = [skill for skill in matches if "POCKET" in skill["states"].values()]
        if not matches and args.name:
            raise ValueError("no matching skill in the selected inventory: %s" % args.name)
        matches.sort(key=lambda item: (-listing_size(item) if args.pocket else 0, item["name"], item["real_path"]))
        for skill in matches[:args.limit]:
            size = "  (%d listing chars)" % listing_size(skill) if args.pocket else ""
            print(state_line(skill) + size)
            if args.name:
                print("  %s" % skill["real_path"])
        if args.pocket:
            print("Automatic listing sizes for scanned hosts (characters):")
            for tool, budget in report["budget"].items():
                if isinstance(budget, dict) and (not args.tool or tool in args.tool):
                    limit = "/%d" % budget["limit"] if budget["limit"] is not None else ""
                    print("  %s  %d%s across %d skill(s)" % (tool, budget["total"], limit, budget["pocket_skills"]))
        return 0
    except ValueError as exc:
        print("skill-audit: %s" % exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("skill-audit: %s" % exc, file=sys.stderr)
        return 3


def parser() -> argparse.ArgumentParser:
    commands = "Commands: tui, list, install, mode, archive, pack, where, usage. Run a command with --help for options."
    arg = argparse.ArgumentParser(description="Offline inventory and management of personal agent skills.",
                                  epilog="Audit exit 0: clean/warnings; 1: strict warnings; 2: errors; 3: script failure. " + commands)
    arg.add_argument("--repo", action="append", default=[], metavar="PATH",
                     help="Repository to scan (repeatable; treated as an audit context, not proof of host folder trust)")
    arg.add_argument("--config", help="TOML config path (default ~/.skill-audit.toml)")
    arg.add_argument("--json", action="store_true", help="Emit full JSON report (wins over --format)")
    arg.add_argument("--format", choices=("text", "github"), default="text",
                     help="github: emit one workflow command per finding for inline PR annotations, "
                          "instead of the text report. Never changes the exit code.")
    arg.add_argument("--markdown", metavar="PATH", help="Also write full Markdown report to PATH")
    arg.add_argument("--quiet", action="store_true",
                     help="Suppress Inventory, Budget and Pocket check. Summary, Errors, "
                          "Warnings, Notices, Name collisions, Overlap candidates and "
                          "Recommended actions still print. Never changes the exit code.")
    arg.add_argument("--tool", choices=TOOLS, action="append", help="Limit scan to a tool")
    arg.add_argument("--strict", action="store_true", help="Warnings exit 1")
    arg.add_argument("--version", action="store_true", help="Print version and paths-verified date")
    return arg


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("tui", "refresh-shelves"):
        # A PATH symlink executes this file under its launcher directory on
        # some interpreters. Resolve it before importing the neighboring UI.
        directory = str(Path(__file__).resolve().parent)
        if directory not in sys.path:
            sys.path.insert(0, directory)
        if argv[0] == "tui":
            from skill_dashboard import main as run
        else:
            from skill_sync import main as run
        return run(argv[1:], Path.home().resolve())
    if argv[:1] in (["where"], ["usage"]):
        directory = str(Path(__file__).resolve().parent)
        if directory not in sys.path:
            sys.path.insert(0, directory)
        from skill_usage import main as usage_main
        return usage_main(argv, Path.home().resolve())
    if argv and argv[0] in MANAGEMENT_COMMANDS:
        return management_main(argv, Path.home().resolve())
    args = parser().parse_args(argv[1:] if argv[:1] == ["audit"] else argv)
    if args.version:
        print("skill-audit %s (PATHS_VERIFIED %s)" % (VERSION, PATHS_VERIFIED)); return 0
    try:
        report = build_report(args)
        if args.markdown:
            Path(args.markdown).expanduser().write_text(markdown_for(report), encoding="utf-8")
        if args.json: print(json.dumps(report, indent=2, sort_keys=True))
        elif args.format == "github": print("\n".join(github_lines(report)))
        else: print("\n".join(lines_for(report, args.quiet)))
        severities = {item["severity"] for item in report["findings"]}
        return 2 if "error" in severities else (1 if args.strict and "warning" in severities else 0)
    except Exception as exc:
        print("skill-audit failed: %s" % exc, file=sys.stderr); return 3


if __name__ == "__main__":
    raise SystemExit(main())
