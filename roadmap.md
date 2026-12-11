# Roadmap and Implementation Status

Status reconciled December 11, 2026 (`v1.4.0`). `skill-audit` has grown from a single-file read-only static auditor into a local, single-user, standard-library CLI and terminal dashboard for auditing, installing, routing, archiving, and measuring personal Agent Skills across Claude Code, Codex, Gemini CLI, and Antigravity, while keeping the Claude Desktop account cache visible as a separate inventory.

All 80 deterministic self-checks pass offline with zero third-party packages:
- `python3 test_skill_audit.py` (66 checks: parser, discovery, host overrides, budgets, management transactions, rollback, dashboard helpers)
- `python3 test_skill_usage.py` (5 checks: repo-local `where` scan and Claude Code session-log `usage` attribution)
- `python3 test_route_check.py` (9 checks: model-routing harness grading, skip semantics, infrastructure exit codes)

## v1.4.0: Personal Library Management, TUI Dashboard, and Usage Analytics (implemented)

- **Transactional bundle lifecycle (`skill_audit.py`):** Added `list`, `install [--replace] [--mode] [--gemini]`, `mode <name> <shelf|pocket> [--gemini]`, `archive <name>`, and `pack <name> [output]`. Writes serialize under `~/.skills/.skill-audit.lock` (`O_NOFOLLOW | O_NONBLOCK` + `flock`), stage on the backup filesystem, save timestamped recovery copies in `~/.skill-backups/`, validate structural rules before swap, and roll back links and files if a settings write fails.
- **Interactive terminal dashboard (`skill_dashboard.py`):** Added `skill-audit tui` (`curses`) for inspecting local skills, account cache entries, per-host listing character totals, and health findings; editing or creating drafts in `~/.skill-drafts/` via `VISUAL`/`EDITOR` with baseline conflict detection; toggling per-host settings; pausing/resuming local discovery links; and archiving/restoring personal bundles.
- **Project and session-log analytics (`skill_usage.py`):** Added read-only `skill-audit where` (finds repo-local skill links and diverging copies across `~/Projects`) and `skill-audit usage` (counts real `Skill` tool runs and typed `/skill` commands in Claude Code JSONL session logs and highlights idle automatic skills).
- **Host override parity:** Added Antigravity `~/.gemini/config/skills.json` top-level `exclude` detection (`DISABLED` when excluded without a legacy non-portable override, `UNKNOWN` otherwise) and Codex `[[skills.config]]` `name = "..."` matching alongside `path = "..."` with file-order precedence.
- **Practical operator guide (`docs/HAPPY-PATH.md`):** Added an everyday command and `tui` workflow guide focused on staying untangled across local hosts and Claude Desktop.

## v1.2.0: Host-Override Modeling and Authoring Standard (implemented)

- **Host-level override resolution:** Modeled Claude Code `~/.claude/settings.json` `skillOverrides` (`on`, `name-only`, `user-invocable-only`, `off`), Codex `~/.codex/config.toml` `[[skills.config]] enabled`, and Gemini CLI persistent multi-layer `skills.enabled`, `admin.skills.enabled`, and union-merged `skills.disabled` arrays. Added `DISABLED` to the audit vocabulary.
- **Portable Agent Skills structural validation:** Enforced 1-64 character lowercase-hyphen skill names, 1,024-character description cap, `compatibility` string limits, and `metadata` string-to-string mapping checks.
- **Filtered-scan accuracy:** Scoped `--tool` pocket-intent and overlap-suppression checks so excluded hosts never manufacture false global drift.
- **Authoring standard (`docs/skill-best-practices.md`):** Added a self-contained specification for translating raw instructions into portable `~/.skills` bundles with staged previews and atomic installation rules.

## v1.0 to v1.1: Static Auditor and Live Routing Harness (implemented)

- **Offline static audit (`skill_audit.py`):** Symlink-resolving discovery across global, legacy, project, and nested roots; conservative stdlib YAML/TOML readers; description routing-quality checks; per-tool collision precedence tables; lexical overlap, reciprocal named boundary, and trigger-phrase containment (`intent_shadow`) heuristics; `[overlap].suppress` with stale-entry warnings; dangling `skills/<name>/SKILL.md` reference checks; vendor-skill finding demotion (`[vendor-installed]`); per-host listing budget math; and text, JSON, Markdown, and GitHub annotation output formats.
- **Live routing harness (`route_check.py`):** Separate opt-in evaluator using `claude -p --disable-slash-commands` against JSONL prompt suites (`cases/*.jsonl`) with `--repeat N` pass-rate measurement, automatic `SKIP` for non-pocket targets, and distinct exit codes for routing misses (`1`) versus CLI/timeout errors (`3`).
- **Documentation suite (`docs/`, `skill-setup.md`, `brief.md`):** Library mental model, manual cleanup path, finding-code remediation catalog, annotated clean exemplar, paste-ready authoring prompts for Claude Projects / Custom GPTs / Gemini Gems, and plain-language `docs/eli5/` guides.

## Next: Hardening and Maintenance Queue (planned, not yet implemented)

1. **Claude Code account-sync directory isolation (`~/.claude/skills/synced/`):** Scope or prune Claude Code's `synced/<bucket>/` subdirectory so whole-directory symlinks (such as `~/.agents/skills -> ~/.claude/skills`) do not attribute Claude account-synced skills to 1-level hosts (Codex, Gemini CLI, Antigravity) or trigger `discovery_links` conflict blocks during `install`, pause/resume, or archive restore.
2. **Apostrophe-safe quoted-trigger extraction:** Tighten `quoted_phrases()` in `skill_audit.py` so contractions and possessives (`Ryan's`, `let's`) paired with single-quoted trigger lists cannot extract `", "` as a shared trigger phrase, and print `shared_quoted_phrases` in text overlap lines whenever a quoted phrase triggers a 0-shared-term match.
3. **Deeper `usage` log coverage and canonical-only `mode` hints:** Switch `collect_usage()` in `skill_usage.py` from `glob("*/*.jsonl")` to `rglob("*.jsonl")` so nested subagent transcripts are counted, normalize `/plugin:skill` `<command-name>` tags against known names, and emit `skill-audit mode <name> shelf` hints only for canonical `~/.skills/<name>` bundles.
4. **TUI and packaging ergonomics:** Show single-host or max per-host listing size rather than cross-host sums in `listing_size()`, honor direct frontmatter `disable-model-invocation` edits saved from `tui` (`E`), surface `"a / b"` overlap findings in per-skill `tui` detail views, set a low `ESCDELAY` for instant `Esc` response on macOS `curses`, and support clean overwrite or missing-parent handling in `skill-audit pack`.
5. **Quarterly vendor path and behavior verification:** Re-verify vendor documentation and update `PATHS_VERIFIED` (currently `2026-08-06`) and the compatibility review date in `docs/skill-best-practices.md`, including checking whether Antigravity officially documents `disable-model-invocation` support and workspace-over-global exclusion precedence.
