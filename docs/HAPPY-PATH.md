# Happy Path: Using `skill-audit` Without Getting Tangled

This guide covers the shortest, lowest-friction way to run your personal skill library day to day across Claude Code, Codex, Gemini CLI, and Antigravity.

## 1. Set up the short command once

Link the script onto your `PATH` so you can run `skill-audit` from anywhere instead of typing paths to this repo:

```sh
mkdir -p ~/.local/bin
ln -s "$PWD/skill_audit.py" ~/.local/bin/skill-audit
```

Optional shell aliases for `~/.zshrc` if you check or toggle skills often:

```sh
alias sa='skill-audit'
alias sat='skill-audit tui'
alias sal='skill-audit list --pocket --limit 10'
```

Verify the command works:

```sh
skill-audit --version
```

## 2. Three rules that prevent 90% of tangles

1. **Keep one personal copy in `~/.skills/<name>/`.** Let `skill-audit install` create the discovery symlinks into your local tools. Do not copy skill folders into `~/.claude/skills`, `~/.agents/skills`, or `~/.gemini/skills` by hand.
2. **Default to `shelf`, earn `pocket`.** A `pocket` skill loads its name and description into context on every session. Reserve `pocket` for the small handful of skills (around 3 to 6) that an agent must notice without being asked. Put everything you invoke by name (`/grill-me`, `$preordain`) on the `shelf`.
3. **Separate local tools from your Claude account.** `~/.skills/` feeds Claude Code, Codex, Gemini CLI, and Antigravity on this Mac. Claude Desktop (and claude.ai web/Cowork sessions) use a separate account-synced library. Edits in `~/.skills/` never reach Claude Desktop automatically; use `skill-audit pack <name>` when you want to upload an updated copy in the Claude app.

## 3. Everyday workflows

### See what is installed and what costs context

List all discovered skills and their mode per host (`POCKET`, `SHELF`, `DISABLED`, `UNKNOWN`, or `UNLINKED`):

```sh
skill-audit list
skill-audit list startday
```

Inspect automatic skills ranked by listing size, plus per-host budget totals:

```sh
skill-audit list --pocket --limit 10
skill-audit list --pocket --tool claude
skill-audit list --pocket --managed
```

Open the interactive terminal dashboard when browsing, editing, or toggling several skills at once:

```sh
skill-audit tui
skill-audit tui --editor 'code --wait'
```

Useful keys inside `tui`:
- `Enter`: inspect full `SKILL.md`, discovery paths, and audit findings
- `/`: filter by name
- `B`: sort by listing character size
- `X`: filter to skills with errors or warnings
- `G`: view library-wide audit findings
- `S` / `K`: set bundle mode to `shelf` or `pocket` for Claude Code and Codex
- `H`: set a single host override (Claude `name-only` / `off`, Codex on/off, Gemini on/off, Antigravity exclusion)
- `P`: pause or resume all local discovery symlinks for a personal skill without deleting it
- `E` / `N` / `D`: edit the selected skill, start a new draft, or resume a saved draft
- `A` / `U`: archive a personal skill to `~/.skill-backups/` or restore an archived one

### Install or update a personal skill

Install a skill folder (or point directly at its `SKILL.md`). New installs default to `shelf` unless the skill name is already listed under `[pocket]` in `~/.skill-audit.toml`:

```sh
skill-audit install /path/to/my-skill
```

Gemini CLI has no `shelf` mode (only enabled or disabled). To keep a shelved skill from consuming Gemini listing context, disable it in Gemini during install:

```sh
skill-audit install /path/to/my-skill --mode shelf --gemini off
```

Update an existing personal skill in `~/.skills/<name>/`. This saves a timestamped backup under `~/.skill-backups/<name>/`, preserves any extra files already in the installed bundle, and keeps your current routing mode unless you pass `--mode`:

```sh
skill-audit install --replace /path/to/my-skill
```

### Move a skill between `shelf` and `pocket`

Switch a canonical `~/.skills/<name>` bundle to explicit-only (`shelf`) and turn it off in Gemini:

```sh
skill-audit mode my-skill shelf --gemini off
```

Promote a canonical bundle to automatic invocation (`pocket`) across Claude Code, Codex, and Gemini:

```sh
skill-audit mode my-skill pocket --gemini on
```

Record your intended automatic skills in `~/.skill-audit.toml` so `skill-audit audit` tells you right away if a skill drifts into `pocket` by accident:

```toml
[pocket]
skills = [
  "startday",
  "session-handoff",
  "past-chat-archaeologist",
  "idea-pressure-tester",
  "new-project-kickstart"
]
```

*(Note: keep arrays on a single line if you ever run on Python 3.9 or 3.10 without `tomllib`.)*

### Trim unused automatic skills with real session data

Check which skills actually ran in Claude Code transcripts over the last 60 days, and list automatic skills with zero runs:

```sh
skill-audit usage
skill-audit usage --days 30
skill-audit usage --by-project
```

Before running a printed `skill-audit mode <name> shelf` suggestion from `usage`, check where the skill lives (`skill-audit list <name>`):
- If its path is under `~/.skills/<name>`, `skill-audit mode <name> shelf` works directly.
- If it is a vendor skill, plugin skill, or Claude account-synced skill, `mode` will refuse because it is not a canonical `~/.skills` bundle. Turn those off in the host app, `/skills` in Claude, or `skill-audit tui` (`H` for host overrides).

To see which repositories under `~/Projects` carry repo-local skill links or diverging copies:

```sh
skill-audit where
skill-audit where --by-project
skill-audit where my-skill
```

### Archive, restore, or export to Claude Desktop

Retire a personal skill locally (unlinks discovery paths and moves the bundle into `~/.skill-backups/<name>/`):

```sh
skill-audit archive my-skill
```

Restore an archived skill (or press `U` inside `skill-audit tui`):

```sh
skill-audit install ~/.skill-backups/my-skill/<timestamp>/my-skill
```

Build a clean `.zip` (excluding Codex's `agents/openai.yaml`) to upload into Claude Desktop or claude.ai (`Settings -> Skills`):

```sh
skill-audit pack my-skill
skill-audit pack my-skill ~/Downloads/my-skill.zip
```

`pack` refuses to overwrite an existing `.zip` at the target path; remove the old `.zip` or pass a new output path when re-packing.

## 4. Deeper verification when something changes

Everyday management does not require reading the full audit report. Run the deeper checks only when you change descriptions, rewire paths, or debug a skill that did not fire.

### Static library audit (offline, instant, read-only)

```sh
skill-audit audit --quiet
skill-audit audit --strict
skill-audit audit --repo ~/Projects/some-repo
```

- Exit `0`: clean (or warnings only, without `--strict`).
- Exit `1`: warnings present when `--strict` is set.
- Exit `2`: structural errors (missing frontmatter, unparseable `description`, invalid skill name) that prevent reliable routing.

### Live model routing check (uses `claude` CLI, costs tokens)

Static checks prove a skill is discoverable and valid; they cannot prove a model will pick it for a prompt. When tuning a `pocket` description or separating two similar skills, add prompts to `cases/<skill>.jsonl` and run:

```sh
python3 route_check.py cases/new-project-kickstart.jsonl --repeat 3
```

Only `POCKET` skills are tested. `SHELF`, `DISABLED`, and `UNKNOWN` expectations are marked `SKIP` without spending model calls.

## 5. Common tangles and how to avoid them

- **Whole-directory symlinks between tool folders:** Prefer real directories at `~/.claude/skills`, `~/.agents/skills`, and `~/.gemini/config/skills` containing per-skill symlinks into `~/.skills/` (which is what `skill-audit install` manages). If `~/.agents/skills` is a single directory symlink pointing to `~/.claude/skills`, internal subdirectories that Claude Code creates (such as `~/.claude/skills/synced/`) get exposed to every recursive scan and can trigger false conflict errors during `install` or restore.
- **Linking both `~/.agents/skills` and `~/.gemini/skills`:** Gemini CLI scans both as user-level paths. `skill-audit install` links `~/.agents/skills` (covering both Codex and Gemini) and leaves `~/.gemini/skills` untouched so skills do not load twice in the same Gemini tier.
- **Unquoted colons or comments in `SKILL.md` frontmatter:** In YAML, `: ` (colon + space) and ` #` (space + hash) end a plain unquoted value. Always wrap descriptions in double quotes: `description: "Does X: details here. Use when..."`.
- **Editing `disable-model-invocation` by hand inside `tui` (`E`):** `tui` edits preserve the installed bundle's routing mode on save. Use `S` (`shelf`), `K` (`pocket`), or `skill-audit mode <name> ...` to flip invocation modes cleanly so Claude frontmatter and Codex `agents/openai.yaml` stay in sync.
- **Chasing `[vendor-installed]` notices or muting unread overlaps:** Vendor skills (Codex `.system` and Claude Desktop built-ins) have quality warnings demoted to `notice` so they never fail `--strict`. For overlap warnings on your own skills, read both descriptions and add an explicit negative boundary (`Do not use for X; hand off to Y.`) before reaching for `[overlap] suppress` in `~/.skill-audit.toml`.

## 6. Where to look next

- Command and flag reference: [README.md](../README.md)
- Conceptual map (`~/.skills` vs. discovery vs. modes): [library-model.md](library-model.md)
- Finding codes and fixes: [dos-and-donts.md](dos-and-donts.md)
- Authoring standard for new skills: [skill-best-practices.md](skill-best-practices.md)
- Clean annotated skill template: [exemplars/skill-example.md](exemplars/skill-example.md)
- Full audit mechanics and JSON schema: [living-manual.md](living-manual.md)
- Manual first-time cleanup from scattered folders: [HAPPYPATH.md](HAPPYPATH.md)
