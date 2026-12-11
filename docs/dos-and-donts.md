# Do's and don'ts

Every rule here maps to a finding code `skill_audit.py` actually emits. If a rule
isn't worth a code, it isn't worth a rule.

`../skill-setup.md` covers per-tool wiring, `HAPPY-PATH.md` covers everyday CLI
and `tui` operation, and `HAPPYPATH.md` covers manual library repair. This file
is the failure catalogue: what people get wrong, and what the audit says when
they do.

---

## Descriptions

The description is the whole routing decision. The agent picks a skill by reading
descriptions, not bodies — a perfect 400-line body behind a vague description
never runs.

**Do state the boundary, not just the job.** A good description says what selects
the skill and, where a nearby skill exists, what does not. Do not rewrite with
synonyms merely to lower an overlap count; that hides a review signal without
making routing clearer. See [the routing-contract guidance](living-manual.md#write-for-distinction-not-for-the-threshold).

**Do put the distinctive noun in the first 100 characters.**

```yaml
description: Brand voice rules for public writing. Use when the user drafts a post.
```

**Don't open with filler verbs.** `create`, `generate`, `write`, `make`, `help`,
and `content` are stopwords to the audit, because they're stopwords to a router
too — every skill claims them.

```yaml
# → notice: late_job_noun
description: Create content for the user that you write and make
```

That line has no distinctive term at all in its first 100 characters. It reads
like a job description and routes like noise.

**Don't write a description that is only filler.** `helps`, `general`, `various`,
`anything`, `assists`, `things` — if these are all that's left after stopwords,
you get `vague_description`. This check is deliberately narrow: it fires only
when there is nothing else, so a hit means the description is genuinely empty of
signal, not merely wordy.

**Do state when it fires, in words the checker recognizes.** Accepted forms:

| Phrase | Example |
|---|---|
| `Use when …` | `Use when the user asks for a tone pass.` |
| `Use before …` / `Use after …` | `Use before publishing a story.` |
| `Use at the start/end of …` | `Use at the end of a completed session.` |
| `When the user …` | `When the user pastes a stack trace.` |
| `for … requests` | `for incident postmortem requests` |

Anything else is `missing_trigger`. Note that `use as` is deliberately *not*
accepted — it matches ordinary prose ("a palette to use as inspiration") and
would defeat the check.

**Do keep it between 40 and 500 characters.** Under 40 is `thin_description` and
almost certainly can't route. Over 500 is `bloated_description` — that's body
material sitting in every session's context.

**Don't let `name` + `description` exceed 1536 characters.** That's Claude's
per-entry listing cap (`entry_cap_exceeded`). Past it, the entry is a liability
whatever it says.

---

## One copy on disk

**Do keep one real folder and link to it.** One source directory, symlinked into
each tool's path. The audit resolves symlinks and dedupes by real target, so one
folder reachable from four cupboards reports as **one** skill with a
reachable-from list — which is what you want to read.

**Don't copy a skill into each tool's directory.** Copies drift. Two copies of
one name is `name_collision`, and the report then has to tell you which one wins
under each tool's precedence — including the fact that Claude's skill precedence
(personal beats project) is the **opposite** of Claude's settings precedence, and
that Codex doesn't resolve collisions at all; it asks you to pick.

**Don't point two of a tool's paths at the same target.** If `~/.gemini/skills`
and `~/.agents/skills` resolve to the same place you get `double_link` — harmless
but a sign the wiring was done twice.

**Do clean up dangling links.** Each one is its own `broken_symlink` finding,
including links nested below the scan root, and including two separate links that
happen to point at the same missing target. Two dead links are two cleanups.

**Do use Antigravity's documented `~/.gemini/config/skills/` global path or
workspace `.agents/skills/`.** Backward-compatible workspace `.agent/skills/`
also loads. The older global `~/.gemini/antigravity/skills/` and
`~/.gemini/antigravity-cli/skills/` roots are scanned but flagged
`non_portable_path`.

---

## Pocket vs shelf

POCKET means the agent invokes it on its own, so its effective listing metadata
sits in context **every session**. That is normally name plus description;
Claude's `name-only` override carries only the name. SHELF means explicit
invocation only.

**Do shelve anything you'd invoke by name anyway.** A skill you always call
deliberately costs you context for nothing as POCKET.

**Don't leave everything pocket by default.** The graded Claude and Codex
budgets are small, and they fill faster than people expect. Gemini's enabled
listing is counted too, but not graded because no published limit exists:

```
Claude: 2259/2000 chars across 12 pocket skills (over)
Codex:  10907/4000 chars across 41 pocket skills (over)
```

That's a real 57-skill library. Claude's budget is 1% of the context window,
Codex's is 2% capped at 8000.

**Do write down which skills are meant to be pocket**, in `~/.skill-audit.toml`:

```toml
[pocket]
skills = ["startday", "session-handoff", "brand-voice"]
```

Without it, the audit can only warn once you pass five pocket skills
(`pocket_count`). With it, it names the drift in both directions:
`intended_shelf_pocket`, `intended_pocket_shelf`, and `intended_missing` for a
config entry with no skill on disk — a stale config or a typo, not a mistaken flag.
When every selected tool reports an installed configured skill as `UNKNOWN`, the
audit lists it under `intended_mode_unknown` without manufacturing a drift
finding. A selected-tool SHELF or DISABLED state is likewise informational under
`--tool` (`intended_selected_nonpocket`), because the pocket list's rule is
"POCKET in any host" and an excluded host may satisfy it. The unfiltered audit
still enforces the global decision.

**Don't expect the config to govern a repo's own skills.** Project-scope skills
are counted and listed separately, never measured against a global pocket list.

**Don't try to shelve a Claude Desktop skill from this file.** That switch lives
in the app, so the audit lists Desktop pocket skills separately rather than
calling them drift you could fix here. For the same reason, don't chase the
quality warnings on skills you didn't write: Anthropic's Desktop built-ins and
Codex's bundled `.system` skills are demoted to `notice` and tagged
`[vendor-installed]`, so they never fail `--strict`. They still count against
your listing budget, which is the part you *can* act on — by shelving them.

**Don't set host controls to disagree accidentally.** `disable-model-invocation: true`
for Claude and `policy.allow_implicit_invocation: false` in `agents/openai.yaml`
for Codex are the same intent; setting one and not the other is
`mode_disagreement`. (`skill-audit mode <name> shelf` sets both together.)
Gemini has no explicit-only shelf, but `skills.disabled` makes a skill `DISABLED`
and `skills.enabled: false` disables the feature. Antigravity reports `DISABLED`
when excluded in `~/.gemini/config/skills.json` (without a legacy non-portable
copy) and otherwise stays `UNKNOWN` — expected, not a failure.

**Do check host overrides before editing a correct skill file.** Claude Code's
`~/.claude/settings.json` `skillOverrides` can make a skill POCKET, SHELF, or
DISABLED regardless of frontmatter. Codex's `~/.codex/config.toml`
`[[skills.config]]` (`path` or `name`) `enabled = false` makes it DISABLED.
Gemini union-merges `skills.disabled` across persistent settings layers and
honors `skills.enabled: false`. Antigravity honors `exclude` in
`~/.gemini/config/skills.json`. A disabled skill cannot be fixed by changing its
routing description.

---

## Frontmatter

The parser accepts an intentionally small YAML subset and **flags** anything
outside it rather than guessing. A guess here silently corrupts every downstream
check.

**Do quote a description containing `: ` or ` #`.** These genuinely terminate a
YAML plain scalar:

```yaml
description: Does a thing: then another        # → error: unparseable_field
description: "Does a thing: then another"      # fine
description: Refactors C# code                 # fine — a bare # is legal
```

**Don't use anchors, aliases, tags, or inline flow mappings** (`&ref`, `*ref`,
`!tag`, `{a: 1}`). All rejected, all `unparseable_field`. Supported forms are
plain scalars, quoted scalars, flow lists (`[Read, Grep]`), block lists, and
block scalars (`|`, `>`).

**Do match `name` to the directory name.** Mismatch is `name_mismatch`; the
directory is what the tools key on. Both names must use 1–64 lowercase letters,
digits, and single hyphens; violations are `invalid_name` errors.

**Do honor the portable structural limits.** Description is capped at 1,024
characters (`invalid_description`); `compatibility` must be a non-empty string
of at most 500 characters (`invalid_compatibility`); and `metadata` must be an
indented string-to-string mapping (`invalid_metadata`). The tighter 40–500
description range remains the routing-quality target.

**Don't invent frontmatter fields.** Recognized: `name`, `description`,
`allowed-tools`, `disable-model-invocation`, `paths`, `when_to_use`, `license`,
`metadata`, `compatibility`, `argument-hint`. Anything else is `unknown_field` —
a notice, not an error, since vendors add fields.

**Do keep `SKILL.md` under 500 lines.** Past that is `oversized_body`; move
detail into sibling reference files the skill points at.

---

## Running it

**Do run it before you debug a skill that "isn't working."** Most of those are
discovery problems — the tool never looked in that directory — and they're
invisible until something enumerates the paths for you.

**Do use `--strict` in CI and plain mode locally.** Warnings exit 0 by default on
purpose: a thin description shouldn't break a pipeline you didn't intend it to.

**Don't filter on message text.** Filter on `code` — the messages are written for
humans and will be reworded. The full list is `FINDING_CODES` at the top of
`skill_audit.py`; do not hard-code a count that drifts when the schema grows.

**Don't read `intent_shadow` as a routing failure.** It fires when one skill's
quoted trigger phrase is a whole-word slice of another's — a hint that the two
compete, not proof either is unreachable. It is a notice on purpose and cannot
fail `--strict` on its own. Which skill wins is the model's call; use
`route_check.py` if you want that measured rather than guessed.

**Do fix `dangling_reference` by renaming the pointer, not by ignoring it.** It
means a body says `skills/<name>/SKILL.md` and no such skill is in the scanned
library — a rename or a delete that rotted the reference. Only path-shaped
mentions count; a bare skill name in prose is indistinguishable from English, so
the check stays quiet about those. A reference to a shelved skill is *not*
flagged: explicit invocation is exactly what shelving is for.

**Don't read overlap findings as conflicts.** Overlap is word similarity between
descriptions — a hint to go read both files. Two skills can give flatly opposite
instructions in prose that shares no vocabulary, and this tool will never catch
that. See `OVERLAP-REVIEW.md`.

**Don't mute an overlap you haven't read.** `[overlap] suppress` in
`~/.skill-audit.toml` takes pair labels exactly as the report prints them,
separated by ` / ` — real paths when two skills share a name — or a bare skill
name to mute every pair it appears in. Muted pairs are still counted in the
report, and an entry that matches nothing is `suppress_unmatched`, so a renamed
skill can't quietly stop suppressing. Suppressing to clear a report is how the
heuristic stops working.

**Don't trust the paths indefinitely.** `PATHS_VERIFIED` prints on every run.
Codex has already moved once (`~/.codex/skills` → `~/.agents/skills`; both are
still scanned, because the old one still holds installs). Antigravity documents
`~/.gemini/config/skills/` globally and `.agents/skills/` in workspaces, with
backward support for `.agent/skills/`; its older global roots are non-portable.
Re-verify quarterly and update `GLOBAL_PATHS`.

---

## The one it can't check

A skill can pass every check here and still never fire. Whether an agent actually
reaches for it on a given prompt requires running the agent — that's an eval, not
an audit. A clean report means the skill is **discoverable and listed**, which is
necessary and not sufficient.

That eval is `route_check.py` in this repository. It hands a real model the
pocket listing and a request and checks which skill comes back, graded by string
equality against a JSONL of cases. It is a separate tool on purpose: it needs the
`claude` CLI, costs tokens, takes seconds per call, and is non-deterministic —
none of which the auditor is. Use `--repeat N` to measure how *reliably* a route
holds, because a skill that wins two times in three is the finding.
