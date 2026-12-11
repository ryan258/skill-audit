"""Tests for skill_usage.py. Plain functions: run with pytest, or `python3 test_skill_usage.py`."""
import contextlib
import io
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import skill_usage

NOW = datetime.now(timezone.utc)


def write_skill(directory: Path, name: str, body: str = "body") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(
        "---\nname: %s\ndescription: Use when testing %s in a temporary folder.\n---\n%s\n" % (name, name, body),
        encoding="utf-8")


def tool_line(cwd: Path, skill: str, tool_id: str, when: datetime, uuid: str = "u") -> str:
    return json.dumps({"type": "assistant", "cwd": str(cwd), "timestamp": when.isoformat(), "uuid": uuid,
                       "message": {"role": "assistant", "content": [
                           {"type": "tool_use", "id": tool_id, "name": "Skill", "input": {"skill": skill}}]}})


def slash_line(cwd: Path, name: str, when: datetime, uuid: str) -> str:
    return json.dumps({"type": "user", "cwd": str(cwd), "timestamp": when.isoformat(), "uuid": uuid,
                       "message": {"role": "user", "content": "<command-name>/%s</command-name>" % name}})


def build(tmp: Path):
    home, root = tmp / "home", tmp / "Projects"
    write_skill(home / ".claude" / "skills" / "idle-one", "idle-one")
    write_skill(home / ".claude" / "skills" / "used-one", "used-one")
    write_skill(root / "alpha" / ".claude" / "skills" / "used-one", "used-one", "version A")
    write_skill(root / "beta" / ".claude" / "skills" / "used-one", "used-one", "version B")
    link = root / "gamma" / ".claude" / "skills"
    link.mkdir(parents=True)
    (link / "used-one").symlink_to(root / "alpha" / ".claude" / "skills" / "used-one")
    logs = home / ".claude" / "projects" / "-alpha"
    logs.mkdir(parents=True)
    lines = [
        tool_line(root / "alpha", "used-one", "t1", NOW),
        tool_line(root / "alpha", "used-one", "t1", NOW),                       # same id: counted once
        slash_line(root / "alpha", "used-one", NOW, "c1"),                      # typed /used-one
        slash_line(root / "alpha", "clear", NOW, "c2"),                         # built-in: ignored
        tool_line(root / "alpha", "used-one", "t2", NOW - timedelta(days=200)), # outside window
        "not json at all",
    ]
    (logs / "s1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return home, root


def run(argv, home):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = skill_usage.main(argv, home)
    return code, out.getvalue()


def test_where_marks_links_copies_and_differences():
    with tempfile.TemporaryDirectory() as raw:
        home, root = build(Path(raw))
        code, out = run(["where", "--root", str(root)], home)
        assert code == 0
        row = [l for l in out.splitlines() if l.startswith("used-one")][0]
        assert row.split()[1:4] == ["3", "1", "2"], row          # 3 projects, 1 link, 2 copies
        assert "copies differ" in row
        code, out = run(["where", "used-one", "--root", str(root)], home)
        assert "NOT identical" in out and "gamma" in out


def test_usage_counts_once_and_attributes_to_the_project():
    with tempfile.TemporaryDirectory() as raw:
        home, root = build(Path(raw))
        code, out = run(["usage", "--root", str(root)], home)
        assert code == 0
        assert "Counted 2 skill run(s)" in out, out               # tool once + typed once
        row = [l for l in out.splitlines() if l.startswith("used-one")][0]
        assert row.split()[1] == "2", row
        code, out = run(["usage", "--root", str(root), "--by-project"], home)
        assert "alpha  (2 run(s))" in out, out


def test_usage_says_so_when_there_are_no_logs():
    with tempfile.TemporaryDirectory() as raw:
        home, root = build(Path(raw))
        code, out = run(["usage", "--root", str(root), "--logs", str(Path(raw) / "nowhere")], home)
        assert code == 0 and "No Claude Code logs found" in out and "Nothing was counted" in out


def test_idle_automatic_skills_are_listed_and_never_changed():
    with tempfile.TemporaryDirectory() as raw:
        home, root = build(Path(raw))
        before = (home / ".claude" / "skills" / "idle-one" / "SKILL.md").read_text(encoding="utf-8")
        code, out = run(["usage", "--root", str(root)], home)
        assert "skill-audit mode idle-one shelf" in out, out
        assert "mode used-one shelf" not in out
        assert (home / ".claude" / "skills" / "idle-one" / "SKILL.md").read_text(encoding="utf-8") == before


def test_a_plugin_prefixed_run_counts_for_the_plain_name_and_copies_list_once():
    with tempfile.TemporaryDirectory() as raw:
        home, root = build(Path(raw))
        write_skill(home / ".claude" / "skills" / "other-idle", "other-idle")
        write_skill(root / "alpha" / ".claude" / "skills" / "other-idle", "other-idle")  # a second copy
        logs = home / ".claude" / "projects" / "-alpha"
        (logs / "s2.jsonl").write_text(tool_line(root / "alpha", "someplugin:idle-one", "t9", NOW) + "\n",
                                       encoding="utf-8")
        code, out = run(["usage", "--root", str(root)], home)
        assert "mode idle-one shelf" not in out, out           # ran as someplugin:idle-one
        assert out.count("mode other-idle shelf") <= 1, out    # one line, not one per copy


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok    ", name)
            except Exception as exc:  # show every failure, not just the first
                failed += 1
                print("FAILED", name, "->", type(exc).__name__, exc)
    raise SystemExit(1 if failed else 0)
