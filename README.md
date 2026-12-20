# ACDC

> Part of the [AWITHI](https://github.com/awithi-co) family — *AI with AI*. ACDC = **A**gent **C**ontext **D**elivery **C**hannel — AC ↔ DC, context flowing both ways.

**Read this in:** English · [한국어](README.ko.md)

The context of a coding-agent session — what you decided, what's already tried, where you left off — is the most valuable thing in the room. It's also fragile: rate limits stop you mid-flow, compaction leaves the agent foggy on earlier turns, and the trail goes cold across days.

ACDC reads your local Claude Code and Codex sessions to put the context back where you need it.

## What ACDC does

| Skill | What it does | Example invocation |
|-------|--------------|--------------------|
| `resume-codex-session` (Claude side) / `resume-claude-session` (Codex side) | Cross-agent handoff: read the prior session and current repo state, then hand a structured summary to the new agent so it continues rather than echoes the last few messages. | "resume the codex session called api-refactor" |
| `recall-session` | Self-recall: look up your own past session by name or UUID. Returns a timeline summary — what you decided, what changed, where you left off. | "show me yesterday's api-refactor session" |
| `recall-context` | Topic search: find where you discussed something across your sessions, even pre-compaction in the current one. | "where did we decide on the ACDC name" |
| `collaborate` | Discover running CLI sessions, confirm them once, and discuss in one room with any number of Claude Code and Codex sessions while preserving each conversation. | "Discuss this design with Codex and the other Claude" |

Six skills per agent, each plugin self-contained.

## CLI collaboration

Install the updated plugins, open `claude` and `codex` normally, and ask either one to collaborate. ACDC discovers available sessions and asks which one to connect; follow-ups keep that selection. No session UUID, Python launcher, port configuration, or Claude channel flag is needed for the automatic CLI path. Initial plugin/tool trust still applies.

Verified with Claude Code 2.1.314 and Codex 0.166.0 on Linux; the same pair is verified on macOS with Claude Code 2.1.317, including Codex launched with `--no-daemon` as Orca does. Native Windows and WSL run the same runtime; on Windows the hooks, MCP server, brokers and Codex daemon connection are verified end to end with Codex 0.177.3, and the Claude desktop app and Codex Desktop have exchanged room messages live. Claude receives through a bundled background hook; Codex uses its existing shared daemon, or the sessions a `--no-daemon` CLI holds open, and its native queue. Discovery and waiting do not call a model. Message bodies are held only in a bounded live-session buffer, never an ACDC message database. The MCP runtime requires uv/Python 3.11+. See [delivery semantics, permissions, and supported modes](RELAY.md). Desktop apps on macOS and Linux are not yet verified.

## Knowledge: OKF

Recall is continuity within a session's lifetime. Some of what a session produces should outlive it — the choice you made and the two you rejected, the rule an incident earned, the term the work defined. Two skills write those into an [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog) (OKF) v0.2 bundle: a directory of markdown files whose frontmatter is the metadata and whose `.md` links are the graph edges.

| Skill | What it does | Example invocation |
|-------|--------------|--------------------|
| `okf-write` | Author or fix one document as OKF, then validate the bundle. | "add a doc about the retry policy to the knowledge base" |
| `okf-distill` | Read finished Claude Code and Codex sessions and write what should outlive them as nodes. | "distill the api-refactor session into the knowledge base" |

**Node types — three, and no fourth.**

| Type | Records | Must contain |
|------|---------|--------------|
| `Decision` | A choice the work made | what was decided, why, which alternatives were rejected |
| `Lesson` | A rule the work earned | the rule, and the incident that proves it |
| `Concept` | A thing or term the work defined | the definition, and why it matters |

There is deliberately no "current state" node. A record of where the work stands is false within days; the decision that produced it stays true. `okf-distill` rewrites such candidates as the decision behind them, or drops them.

**Provenance.** Each node records where it came from, in the fields OKF v0.2 §5 names: `sources` entries carrying a required `resource` URI — a session becomes `claude-session://<name-or-id>` or `codex-session://<name-or-id>` — and `generated: { by, at }`. `okf_node.py` writes both, so a node can always be traced back to the session it came from.

**Names.** The three roles are fixed; their names follow the bundle. A knowledge base that already calls its lessons `Finding` keeps doing so — the skill reads the existing documents first and only an empty bundle gets the default `Decision` / `Lesson` / `Concept`. Links are written file-relative so that Obsidian's graph view resolves them too; OKF accepts both forms, Obsidian only that one.

**Where the bundle lives.** `.acdc/okf.json` at the repo root holds one key:

```json
{"bundle": "docs/knowledge"}
```

Both skills read it, and write it once (after asking) when it is missing.

**Validation.** `okf-write/scripts/okf_check.sh <bundle> [--strict] [--graph]` runs a vendored copy of the [okf-conformance](https://github.com/Sudhakaran88/okf-conformance) validator (MIT © WitsCode, `scripts/vendor/`), so nothing is downloaded and nothing leaves the machine. It requires `node`; the rest of ACDC does not. The bundle's file set comes from git when the bundle sits in a repository, so ignored and local-only files are never counted. `--graph` writes `<bundle>/okf-graph.html`, a self-contained interactive view.

`okf-distill` reads transcripts, which are not sanitized. The skill strips hostnames, addresses, personal names, internal URLs and credentials before writing a node, and drops a node it cannot write without one — but a bundle you intend to publish deserves a read-through.

## Install

Install through [Woodstock](https://github.com/awithi-co/woodstock).

**Claude Code**, inside the CLI:

```text
/plugin marketplace add awithi-co/woodstock
/plugin install acdc@woodstock
```

**Codex**, in a terminal:

```sh
codex plugin marketplace add awithi-co/woodstock
codex plugin add acdc@woodstock
```

Open both CLIs normally and ask “Discuss this design with the open Codex session.” Select the counterpart once. If a unique session is already named in the request, no extra selection is needed. Initial plugin, hook and tool trust follows each CLI's policy.

For updates, refresh the Woodstock marketplace and update/reinstall `acdc@woodstock`, then reopen the CLI. Keep only one ACDC installation enabled: disable a previous `acdc@acdc` development install before enabling `acdc@woodstock`.

## How it works

Each skill ships two Python helpers:

- a **finder** that scores local session candidates by name, cwd hint, and recency
- a **bounded summarizer** that reconstructs the timeline from the transcript or rollout JSONL

For **handoff**, the skill cross-checks the reconstructed state against the current `git status`, branch, and worktree before producing the summary. The new agent acts on the handoff, not on raw transcript content.

For **recall by identifier**, the same finder/summarizer pair is used without the repo cross-check (the agent already has its own context).

For **topic search**, a `grep_recall.py` helper scans JSONL files (current session + recent partition) and returns matched segments with surrounding event context.

The session-reading helpers use the Python 3 standard library, require no network access, and remain read-only against session storage. The optional messaging runtime has separate SDK dependencies and sends messages to running chats.

## Session storage layout

ACDC only reads these paths; it never writes to them.

### Claude Code — `~/.claude/`

```
projects/<escaped-cwd>/<session-uuid>.jsonl   transcript (full event stream)
sessions/<pid>.json                           live session metadata (name, cwd, status)
tasks/<session-uuid>/N.json                   structured todos
history.jsonl                                 per-prompt log
```

- Sessions are identified by UUID. The transcript file is named `<uuid>.jsonl`, and its parent directory encodes the original working directory (slashes replaced with dashes).
- Session rename events live inside the transcript as `custom-title` records. Live sessions also expose the current name via `~/.claude/sessions/<pid>.json`.
- Tasks are stored as separate JSON files (`{id, subject, description, activeForm, status}`), one per todo item.

### Codex — `~/.codex/`

```
sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl   rollout (event stream, source of truth)
session_index.jsonl                                    {id, thread_name, updated_at} pointer file
shell_snapshots/<...>                                  per-session shell state
history.jsonl                                          per-prompt log
```

- Sessions are identified by UUID. Rollout files are partitioned by date, not cwd.
- `session_index.jsonl` is an accelerator for name lookup. It is not guaranteed to contain every rollout on disk, so the rollout tree is the source of truth.
- Todos and plans are not separate files. They live inline in the rollout as `function_call` events (`update_plan`, `TodoWrite`).

## Requirements

Recall and handoff need Python 3. CLI collaboration additionally requires Linux, macOS, Windows or WSL, Python 3.11+ on PATH as `python3` or `python`, and `uv` for the locked MCP dependencies. On native Windows, Claude Code runs the ACDC hooks through Git Bash, so install Git for Windows. See [supported modes and recovery](RELAY.md).

The OKF bundle checker additionally needs [Node.js](https://nodejs.org) on PATH. Only `okf_check.sh` uses it; the recall and handoff skills do not.

## Privacy & limitations

- ACDC reads local session files for recall and handoff. Selected context enters an agent conversation and follows that agent provider's privacy policy. Native transcript content is not sanitized or redacted.
- Each plugin needs local filesystem access to its own session storage (and to the other agent's storage when used for handoff).
- Session storage formats are owned by their respective products; large version changes may require parser updates.
- When multiple sessions match the same name, the skill shows scored candidates and asks.
- If the original session's working directory was moved or deleted, repo-state verification falls back to filesystem checks.

## Contributors

Each plugin is self-contained: `finder + summarizer` scripts are duplicated rather than symlinked, on the assumption that plugin install ships a directory tree.

> When fixing a bug in `find_*_session.py` or `summarize_*.py`, mirror the fix to the corresponding `recall-session/scripts/` copy. Future work: extract shared helpers to a `_vendor/` location.

### Releasing

Woodstock installs from `main`, so every merge that changes `plugins/` is a release and needs a new version; otherwise installed copies may not update. Write changes under `## Unreleased` in `CHANGELOG.md`, then run:

```sh
python3 scripts/bump_version.py 0.8.0
```

It updates all six version declarations and dates the changelog entry. `tests/test_versions.py` fails if they drift apart. Bump the minor version for new features or breaking changes while on 0.x, and the patch version for fixes.

## License

MIT
