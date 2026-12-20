# skill-audit

A local CLI for installing, managing, and inventorying personal Agent Skills across Claude Code, Codex, Gemini CLI, and Antigravity. It keeps one canonical bundle in `~/.skills` and uses symlinks for discovery. The inventory also reads the Claude Desktop account cache.

## Everyday commands

Tracked Codex shelves refresh when the dashboard opens, on **R**, and while the dashboard is idle. Press **F** for status, then **C** to review overlapping edits. For each conflicting file, use **P** to keep the personal version or **S** to keep the synced version. The review shows both versions' changes from the previous sync. Press **Enter** on the final review to apply your choices or **Esc** to cancel. Refresh keeps the Codex shelf policy and saves previous bundles under `~/.skill-backups`. Run `skill-audit refresh-shelves` for an immediate check.

Use `skill-audit` when the [optional launcher](#optional-launcher) is on your path. From this checkout, use `python3 skill_audit.py` in its place.

| Command | What it does |
|---|---|
| `skill-audit tui` | Open the dashboard for local skills, account cache entries, audit findings, and listing costs. |
| `skill-audit list` | Show each installed skill and its per-host invocation modes. Unlinked canonical skills are included. |
| `skill-audit list woodchipper` | Show one skill's modes and paths. |
| `skill-audit list --pocket --limit 10` | Show the largest automatic listings first, with totals per host. Add `--managed` to see personal bundles or `--tool codex` to focus on one host. |
| `skill-audit install /path/to/new-skill` | Validate, copy and link a folder or its `SKILL.md`. The supplied bundle stays in place. |
| `skill-audit install --replace /path/to/new-skill` | Back up the installed bundle and overlay the supplied files. Keep existing routing unless a mode is specified. |
| `skill-audit mode woodchipper shelf --gemini off` | Keep explicit invocation in Claude Code and Codex, and turn off this skill in Gemini's user settings. |
| `skill-audit mode woodchipper pocket --gemini on` | Enable automatic invocation in the bundle for Claude Code and Codex, and remove Gemini's user-level disable entry. |
| `skill-audit archive woodchipper` | Move the canonical bundle to a timestamped backup and remove its local discovery links. Restore by passing the printed bundle path to `install`. |
| `skill-audit pack woodchipper` | Write `woodchipper.zip` for private upload in Claude's Plugins interface. The ZIP excludes the Codex policy. An optional second argument sets the ZIP path. |
| `skill-audit where` | Show which projects carry which skills, as links or copies. Add a skill name for one skill, or `--by-project` to group by project. Defaults to `~/Projects`; change it with `--root`. |
| `skill-audit usage` | Count real skill runs per project from Claude Code session logs (last 60 days; change with `--days`). Lists automatic skills that never ran, with the command to shelve each. Read-only. |
| `skill-audit audit` | Run the detailed read-only audit. The original flags also work without the `audit` command. |

New installs default to explicit invocation in Claude Code and Codex. A name already in your `[pocket].skills` list defaults to automatic invocation. Use `install --mode shelf` or `install --mode pocket` to choose. Gemini stays available through the shared discovery path and has no shelf mode. Use `--gemini off` on install or mode changes to save its automatic listing cost. Antigravity reports an explicit manifest exclusion when one applies and otherwise reports unknown. Host overrides still apply, and the inventory reports what each host's local files indicate.

Installation checks the requested bundle and conflicting discovery entries. It blocks invalid frontmatter, unsafe paths, and collisions with an existing local entry. Unrelated audit findings can be reviewed separately. A replacement or mode change keeps a recovery copy under `~/.skill-backups`. Archive affects the local library. Claude account uploads and removals happen in Claude.

Inventory and management run offline with no model calls. Listing sizes are measured in characters and describe recurring context cost. Use the shelf for skills you ask for by name, and keep pocket descriptions short enough to identify the task and when to use the skill. The full audit and optional routing harness are available when a specific issue calls for them.

### Terminal dashboard

Run `skill-audit tui` from Terminal. Try `skill-audit tui big tex` (or `sktui big tex` with the local shortcut) to find names containing both words in any order. No quotes or hyphens are needed. Use `--repo PATH` to include project entries. The table shows Claude Code, Codex, Gemini CLI, Antigravity, and the Claude account cache in that order. Press **Enter** to inspect the full skill, paths, and health findings. **B** sorts by listing characters, **X** filters to skills with issues, **G** shows the library audit, and **/** filters by name. **Ctrl+U** clears the filter prompt. Sorting and refreshing keep the same copy highlighted when it remains visible.

- **N** creates a draft and **E** edits the canonical copy. The dashboard opens `VISUAL`, `EDITOR`, or `nano`. To use VS Code, launch with `skill-audit tui --editor 'code --wait'`. Press **Esc** at the save screen to keep the draft, then **D** to resume it. Applying an edit validates it, saves a backup, and keeps the current discovery links.
- **I** installs a bundle. **A** archives the selected personal skill and **U** restores an archived skill using arrow keys and Enter. Account, vendor, and project entries can be inspected.
- **H** changes one interface. Claude Code's settings can control automatic, name-only, explicit, or off. Codex uses a file-specific switch and requires Python 3.11+ for settings edits. Gemini uses its per-name switch. Antigravity uses the personal manifest's exclusion list. Legacy Antigravity CLI folders can take precedence over exclusions. [Antigravity discovery documentation](https://antigravity.google/docs/customization-discovery/).
- **P** pauses or resumes user-level discovery across the local tools for that skill. The canonical copy and per-host preferences are retained. **S** and **K** set explicit or automatic invocation in the bundle for Claude Code and Codex. **R** refreshes from disk.

### Optional launcher

Keep one short command on your existing `PATH` by linking this checkout:

```sh
mkdir -p ~/.local/bin
ln -s "$PWD/skill_audit.py" ~/.local/bin/skill-audit
```

## Start with the library model

Before choosing paths or flags, read [The skill-library model](docs/library-model.md).
It separates the three things that are easy to conflate: the canonical personal
copy, a tool's discovery and collision rules, and that tool's invocation mode.

## Run it

```sh
python3 skill_audit.py
```

Python 3.9 or newer, standard library only. `tomllib` (3.11+) is used for the audit config when available; on older Pythons a small fallback handles the documented audit shape, and a separate narrow reader handles Codex `[[skills.config]]` entries.

## Vocabulary

The report uses four words consistently. They're this tool's terms, not vendor wording.

| Term | Meaning |
|---|---|
| **POCKET** | The agent can invoke it on its own. Its effective listing metadata sits in context every session (normally name plus description; Claude `name-only` carries just the name). |
| **SHELF** | Explicit invocation only. The agent won't reach for it. |
| **UNKNOWN** | The tool has no documented flag for this, so the state can't be determined. |
| **DISABLED** | The host explicitly hides or disables this skill; it is not invocable there. |

`UNKNOWN` is an expected state, not a failure. Antigravity reports `DISABLED` when a skill name is excluded in `~/.gemini/config/skills.json` (without a legacy non-portable discovery entry) and otherwise reports `UNKNOWN` because it has no readable per-skill shelf flag; malformed or unreadable host configuration is likewise never guessed. Gemini CLI is different: the audit reads its persistent `skills.enabled` and union-merged `skills.disabled` settings, so a valid Gemini configuration reports `POCKET` or `DISABLED`.

## What it checks

**Per skill** — frontmatter parses; portable name, description, compatibility, and metadata limits; `name` matches the directory; description length, trigger language, vagueness, front-loading; body over 500 lines; invocation state *per tool*. Claude combines `disable-model-invocation` with `~/.claude/settings.json` `skillOverrides`; Codex combines `agents/openai.yaml` → `policy.allow_implicit_invocation` with `~/.codex/config.toml` `[[skills.config]]` (`path` or `name`) `enabled`; Gemini merges persistent system, user, and explicitly audited workspace settings, including `skills.enabled` and `skills.disabled`; Antigravity checks `~/.gemini/config/skills.json` `exclude`. An explicit host-off setting reports `DISABLED` and overrides file-local routing metadata.

**Claude Desktop** is inventoried from its account cache. The audit reads the cache's `manifest.json` for enabled status and compares names and descriptions within each library. Claude Code can also sync account skills on supported signed-in sessions. The Claude Code totals here cover filesystem discovery. Use `/skills` in Claude Code to inspect its account-synced entries. [Claude skills documentation](https://support.claude.com/en/articles/12512180-use-skills-in-claude).

**Across skills** — name collisions (every location, plus which copy actually wins under each tool's documented precedence, plus Gemini's within-tier preference for `.agents/skills` over `.gemini/skills` — observed, not vendor-documented: re-checked 2026-08-06, the Gemini docs call the two "aliases" and state no within-tier order, but `gemini skills list --all` prints which path overrides which), description overlap candidates, reciprocal named handoffs (kept visible as non-blocking notices), trigger-phrase containment (one quoted trigger is a whole-word slice of another — a hint that the pair competes, not proof that either is unreachable; which one gets picked is the model's call), dangling `skills/<name>/SKILL.md` references to skills that aren't installed, context-budget math, and intended-vs-actual pocket count.

Budgets are counted **per tool**: a skill shelved in Claude but pocket in Codex or Gemini costs only the listings where it is pocket. Claude and Codex are graded against documented/conservative limits; Gemini and Claude Desktop totals are counted but not graded because no published limit exists. The pocket check is deliberately broader — a skill counts as pocket if *any* tool that can see it will auto-invoke it — so the numbers can legitimately disagree. Every section prints the rule it used.

The pocket check compares **global-scope skills only** against your config. A repo's own skills aren't governed by a global pocket list, so they're counted and listed separately rather than reported as drift. The same applies to Claude Desktop: that library's on/off switch lives in the app, not in this config, so its pocket skills print under their own heading and are never called drift — a comparison you could not act on isn't a finding.

With `--tool`, config checks are scoped to what the selected tools can establish.
An installed skill whose selected-tool mode is `UNKNOWN` or non-pocket, or a
configured name visible only to an excluded tool, is listed informationally and
never misreported as globally SHELF or missing—the excluded host may satisfy the
config's any-tool POCKET rule. An observed selected-tool POCKET state still
proves pocket status. Unmatched overlap suppressions are likewise judged only on
an unfiltered library scan.

The count itself is by **distinct name**. A skill synced to both your local library and Desktop is one skill in two places, so it counts once.

**Vendor-installed skills** — Anthropic's Desktop built-ins and Codex's bundled `.system` skills — have their quality findings demoted to `notice` and tagged `[vendor-installed]`. You can't edit them, so they must never fail `--strict`. They are still counted and listed: their descriptions consume the same listing budget as yours.

**Symlinks** — every path is resolved and deduplicated by real target, so one folder reachable from four cupboards reports as one skill with a list of reachable-from paths. Broken symlinks are named and skipped, not fatal. If `~/.gemini/skills` and `~/.agents/skills` resolve to the same target, you get a double-link warning.

## Where it looks

Global (skipped quietly and marked "not present" if absent):

| Tool | Path |
|---|---|
| [Claude Code](https://code.claude.com/docs/en/slash-commands) | `~/.claude/skills/` |
| [Codex](https://developers.openai.com/codex/skills) + [Gemini CLI](https://geminicli.com/docs/cli/using-agent-skills/) | `~/.agents/skills/` |
| [Codex](https://developers.openai.com/codex/skills) (legacy) | `~/.codex/skills/` — still scanned; holds the installs on any machine set up before the move |
| [Codex](https://developers.openai.com/codex/skills) (system) | `/etc/codex/skills/` — the documented admin location |
| [Gemini CLI](https://geminicli.com/docs/cli/using-agent-skills/) (alt) | `~/.gemini/skills/` |
| [Antigravity](https://antigravity.google/docs/skills) | `~/.gemini/config/skills/` — documented global path |
| Claude Desktop | `~/Library/Application Support/Claude/local-agent-mode-sessions/skills-plugin/*/*/skills` — macOS, globbed; a separate account-synced library |

`~/.gemini/antigravity/skills/` and `~/.gemini/antigravity-cli/skills/` are also scanned and flagged **non-portable** so older installs do not disappear from the inventory.

Project scope via `--repo`: `.claude/skills/`; `.agents/skills/` for Codex, Gemini, and Antigravity; `.gemini/skills/` for Gemini; and Antigravity's backward-compatible `.agent/skills/`, plus nested copies deeper in the tree, reported separately since they load differently.

An explicitly supplied `--repo` is treated as the workspace context being
audited. The scanner does not model Gemini's interactive folder-trust decision;
if Gemini reports that a folder is untrusted, its workspace skills, settings,
and hooks remain skipped even though the audit can inspect the files.

A skill is any directory containing a `SKILL.md`.

## Flags

| Flag | Effect |
|---|---|
| `--repo PATH` | Add a repo to scan. Repeatable; the repo is treated as the audited workspace context, not proof of host folder trust. |
| `--config PATH` | Use a specific config file (default `~/.skill-audit.toml`) |
| `--json` | Emit the full report as JSON instead of text |
| `--format github` | Emit one GitHub workflow command per finding, for inline PR annotations, instead of the text report |
| `--markdown PATH` | Also write a Markdown report to that path |
| `--quiet` | Skip inventory, budget, and pocket check. Errors, warnings, notices, collisions, and overlaps still print. |
| `--tool NAME` | Limit the scan to `claude`, `codex`, `gemini`, `antigravity`, or `claude-desktop`. Repeatable. |
| `--strict` | Treat warnings as failures |
| `--version` | Print version and the `PATHS_VERIFIED` date |

`--json` overrides `--format` and `--quiet` — JSON is always the full structure. `--markdown` always writes the full report. `--quiet` changes what prints, never the exit code.

## Routing harness

`skill_audit.py` never asks a model anything — it reads files. `route_check.py` is the other half: it hands a real model the pocket listing and a request, and checks which skill comes back.

```sh
python3 route_check.py cases/dhp-context-sync.jsonl --repeat 3
```

Cases are JSONL — `{"query": "...", "expected": "skill-name"}`, or `"expected": null` for "no skill should fire". Routing is classification, so grading is string equality: no second model judging prose, nothing to calibrate. Only POCKET skills are offered; SHELF, DISABLED, UNKNOWN, and absent skills are outside the listing and cannot be routed to. A case expecting one is reported as `SKIP`, costs no model calls, and doesn't count toward the pass rate or the exit code — the sample file above ships with three such cases, since `dhp-context-sync` is shelved.

`--repeat N` runs each case N times and reports a rate. Routing is non-deterministic, and a skill that wins 2 times in 3 is the finding. `--model` picks the alias passed to `claude --model` (default `sonnet`); `--jobs` sets how many calls run in parallel (default 8). Both reject values below 1.

It shells out to `claude -p` with `--system-prompt`, so it needs the CLI on PATH, costs tokens, and takes seconds per call. That is why it is a separate file: the auditor stays offline, instant, and dependency-free.

`route_check.py` returns exit 3 when any model call times out, the CLI fails, or it returns an empty response. Those are harness failures, not routing misses: the affected case has `rate: null`, its error responses are retained under `errors`, and it is excluded from the completed-case score. Exit 1 is reserved for completed calls that selected the wrong skill.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Clean, or warnings only in default mode |
| `1` | Warnings found and `--strict` was passed |
| `2` | Errors found |
| `3` | Script failure |

Warnings alone don't fail the run. A thin description or a possible overlap is something to read, not something that should break a pipeline.

## Config (optional)

`~/.skill-audit.toml`, or `--config`. Missing is fine — the tool runs on defaults and says so. So is malformed: a value of the wrong shape is ignored with a `config_error` warning and the run continues, because a config file should never be able to abort a read-only audit.

```toml
[pocket]
skills = ["startday", "session-handoff", "brand-voice"]

[ownership]
# Declares which skill owns a job area. Overlap between two skills where
# neither is a declared owner gets bumped from NOTICE to WARNING.
"morning brief" = "startday"
"public content" = "brand-voice"

[overlap]
# Mutes overlap pairs you have read and judged benign. An entry is a pair label
# split on " / " exactly as the report prints it (real paths when two skills
# share a name), or a bare skill name to mute every pair it appears in.
# Muted pairs are still counted in the report; an entry matching nothing warns.
suppress = ["idea-refine / interview-me", "interview-me / grill-me"]

[budget]
context_window = 200000
```

## JSON output

Top-level keys: `meta`, `skills`, `findings`, `collisions`, `overlaps`, `dangling_references`, `budget`, `pocket_check`, `recommendations`. Every skill includes per-tool `states`, effective `listing_descriptions`, and any `host_overrides`. Every finding carries `severity` (`error`/`warning`/`notice`), a stable `code`, `skill`, `path`, and `message` — filter on `code`, not the human text. The code list is a constant at the top of `skill_audit.py`.

## Sample

```text
skill-audit 1.4.0 | paths verified 2026-08-06

Summary
-------
26 unique skills; 17 pocket in at least one tool; 26 discovered entries; 7 locations scanned
config: not present; using defaults
present: /Users/you/.claude/skills
not present: /Users/you/.agents/skills

Errors
------
[unparseable_field] Unparseable field 'description' — a plain scalar cannot contain ': '
  or ' #'; wrap the value in quotes (line 3) — /Users/you/.skills/broken-example

Name collisions
---------------
brand-voice — 2 copies:
    /Users/you/.skills/brand-voice [global]
    /Users/you/work/app/.claude/skills/brand-voice [project]
    claude:  /Users/you/.skills/brand-voice wins (personal tier)
    gemini:  /Users/you/work/app/.claude/skills/brand-voice wins (workspace tier)
    codex:   Codex does not resolve collisions; the user picks.

Budget
------
Claude: 4533/2000 chars across 17 pocket skills (over)
Codex:  0/4000 chars across 0 pocket skills (pass)
Gemini: 1180 chars across 4 enabled skills (not measured — no published limit)
Desktop: 7405 chars across 20 enabled skills (not measured — no published limit)
0 skills excluded: only Antigravity can see them, and its mode is UNKNOWN
```

Every section prints even when empty, with a "none found" note. A section that silently vanishes looks like a bug.

## Non-goals

1. **It doesn't detect real conflicts.** Two skills can give opposite instructions in prose that shares no keywords. The overlap check is a word-similarity hint — a human still reads the files.
2. **Audit findings are advisory unless the audit's exit rules say otherwise.** The audit leaves remediation to the explicit management commands or a manual edit.
3. **It doesn't verify triggering.** Whether a skill fires on a given prompt requires running the agent. That's an eval, not an audit — see `route_check.py` below, which is that eval and is deliberately a separate tool.
4. **It doesn't guess Antigravity shelf state.** Antigravity exclusions in `~/.gemini/config/skills.json` report `DISABLED`, and everything else reports `UNKNOWN` because no documented per-skill shelf signal exists there. Gemini's persistent enabled/disabled settings are modeled, but its disable control is not an explicit-invocation shelf.

## Path instability

These paths moved recently. Codex changed from `~/.codex/skills` to `.agents/skills` — both are scanned, because the old location still holds installs on machines set up before the move. Antigravity currently documents `~/.gemini/config/skills/` globally and `.agents/skills/` in a workspace, with backward support for `.agent/skills/`; the older global `antigravity` and `antigravity-cli` roots remain visible as non-portable evidence.

The `PATHS_VERIFIED` date prints on every run so this is hard to forget. **Re-verify quarterly.** Paths live in the `GLOBAL_PATHS` dictionary at the top of `skill_audit.py`.

## Files

- `skill_audit.py` — CLI entrypoint, static offline auditor, and transactional personal-library manager (`list`, `install`, `mode`, `archive`, `pack`, `audit`); standard library only
- `skill_dashboard.py` — interactive `curses` terminal dashboard (`skill-audit tui`) for browsing, drafting/editing, host toggles, pausing, archiving, and restoring
- `skill_usage.py` — read-only project skill locator (`skill-audit where`) and Claude Code session-log usage analyzer (`skill-audit usage`)
- `test_skill_audit.py` — self-check for the auditor, lifecycle manager, and dashboard helpers, no framework: `python3 test_skill_audit.py`
- `test_skill_usage.py` — self-check for `where` and `usage`: `python3 test_skill_usage.py`
- `route_check.py` — the routing harness: asks a real model which skill it would pick. Separate file on purpose; it needs the `claude` CLI and costs tokens.
- `test_route_check.py` — self-check for the harness's grading, model call stubbed: `python3 test_route_check.py`
- `cases/` — JSONL routing cases, one file per skill
- `roadmap.md` — implementation status across releases and queued hardening work
- [docs/HAPPY-PATH.md](docs/HAPPY-PATH.md) — **everyday workflow**: getting the most out of the CLI and TUI without getting tangled
- [docs/skill-best-practices.md](docs/skill-best-practices.md) — standalone standard for translating raw instructions into reviewable, portable skill bundles and safely installing them under `~/.skills`
- `docs/HAPPYPATH.md` — **manual repair sequence**: the linear route from a scattered pile of skill files to a `--strict`-clean library
- `docs/library-model.md` — **orientation first**: canonical copy, tool discovery, and POCKET/SHELF/UNKNOWN/DISABLED in one model
- `docs/living-manual.md` — detailed operational reference for discovery, modes, overlap heuristics, output, and the current skill map
- `docs/eli5/README.md` — kid-friendly guide to the personal skill library and audit
- `docs/eli5/skill-handbook.md` — kid-friendly usage guide for the current personal skills
- `docs/dos-and-donts.md` — finding-by-finding remediation guide mapping every finding code to actionable rules
- `docs/exemplars/skill-example.md` — one complete, verified-clean skill with the reasoning behind every line
- `docs/claude-project-skill-instructions.md` — paste-ready instructions for a Claude Project that writes skills for this library
- `docs/custom-openai-gpt-skill-instructions.md` — the same, for a Custom GPT (measured against the 8,000-character Instructions cap)
- `docs/custom-gemini-skill-instructions.md` — the same, for a Gemini Gem
- `docs/skill-wiki.md` — inventory, routing notes, and canonical-copy setup for installed skills
- `skill-setup.md` — per-tool reference: wiring each of the four cupboard tools and verifying they see your skills (Claude Desktop is not wired this way — see `docs/library-model.md`)
- `brief.md` — the build spec, including the YAML subset the hand-rolled frontmatter parser supports (plus multi-line plain scalars, which the spec omits but real skill files use)
