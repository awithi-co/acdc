# ACDC

[![Tests](https://github.com/awithi-co/acdc/actions/workflows/test.yml/badge.svg)](https://github.com/awithi-co/acdc/actions/workflows/test.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Let your open Claude Code and Codex sessions talk to each other.**

Ask Claude to review a design with Codex, or the other way round. ACDC finds the session that is already open, you pick it once, and the two agents exchange questions and reviews while each keeps its own conversation. No copy-paste, no server, no extra API key, no message database.

It also brings back what a past session decided, so a new session, or the other agent, can pick up where the last one stopped.

**Read this in:** English · [한국어](README.ko.md)

<!-- DEMO: put assets/demo.gif here (30–45 s, under 5 MB). The recording script is in the pull request that added this comment. -->

## Quick start

Install through [Woodstock](https://github.com/awithi-co/woodstock), the AWITHI plugin marketplace.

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

Open both CLIs as usual and ask either one: “Discuss this design with the open Codex session.” Select the counterpart once. If the request already names a unique session, no selection is needed. Initial plugin, hook and tool trust follows each CLI's policy.

To update, refresh the Woodstock marketplace, update or reinstall `acdc@woodstock`, then reopen the CLI. Keep only one ACDC installation enabled: disable a development install (`acdc@acdc`) before enabling `acdc@woodstock`.

## What ACDC does

| Skill | What it does | Example invocation |
|-------|--------------|--------------------|
| `collaborate` | Discover another running CLI session, confirm the counterpart once, and exchange questions and reviews while preserving both conversations. | "Discuss this design with Codex" |
| `resume-codex-session` (Claude side) / `resume-claude-session` (Codex side) | Cross-agent handoff: read the prior session and current repo state, then hand a structured summary to the new agent so it continues rather than echoes the last few messages. | "resume the codex session called api-refactor" |
| `recall-session` | Self-recall: look up your own past session by name or UUID. Returns a timeline summary — what you decided, what changed, where you left off. | "show me yesterday's api-refactor session" |
| `recall-context` | Topic search: find where you discussed something across your sessions, even pre-compaction in the current one. | "where did we decide on the ACDC name" |
| `okf-write` / `okf-distill` | Write what a session decided into an [Open Knowledge Format](OKF.md) bundle that outlives the session. | "distill the api-refactor session into the knowledge base" |

Six skills per agent, each plugin self-contained.

## Supported platforms

| Feature | Where it runs |
|---------|---------------|
| CLI collaboration | Linux and macOS. Verified with Claude Code 2.1.314 and Codex 0.166.0 on Linux, and with Claude Code 2.1.317 and Codex 0.166.0 on macOS. Not supported on Windows. |
| Recall, handoff, OKF | Wherever the CLI and Python 3 run. |
| Claude desktop app (local Code sessions), Codex app | Expected to work and used by the maintainers: local desktop sessions load the same `~/.claude` settings, skills and plugins as the CLI ([Claude Code docs](https://code.claude.com/docs/en/desktop)), and the Codex app shares threads with the CLI through the app-server. Not yet part of the verified matrix above; please report what you see as an [issue](https://github.com/awithi-co/acdc/issues). |
| Remote Codex, Claude desktop SSH or cloud sessions | Not verified. |

## Requirements

| Feature | Needs | Network |
|---------|-------|---------|
| Recall, handoff | Python 3, standard library only | None. Session storage is read, never written. |
| CLI collaboration | Python 3.11+ on PATH as `python3`, and `uv` | The first `uv run` downloads locked dependencies from PyPI. Messages travel over local Unix sockets only. |
| OKF bundle checker | [Node.js](https://nodejs.org) on PATH | None. The validator is vendored. |

## CLI collaboration

Install the updated plugins, open `claude` and `codex` normally, and ask either one to collaborate. ACDC discovers available sessions and asks which one to connect; follow-ups keep that selection. No session UUID, Python launcher, port configuration, or Claude channel flag is needed for the automatic CLI path. Initial plugin/tool trust still applies.

Verified with Claude Code 2.1.314 and Codex 0.166.0 on Linux; the same pair is verified on macOS with Claude Code 2.1.317. Claude receives through a bundled background hook; Codex uses its existing shared daemon and native queue. Discovery and waiting do not call a model. Message bodies are held only in a bounded live-session buffer, never an ACDC message database. The MCP runtime requires uv/Python 3.11+. See [delivery semantics, permissions, and supported modes](RELAY.md). For desktop apps, see [Supported platforms](#supported-platforms).

## How it works

The recall and handoff skills ship two Python helpers each:

- a **finder** that scores local session candidates by name, cwd hint, and recency
- a **bounded summarizer** that reconstructs the timeline from the transcript or rollout JSONL

For **handoff**, the skill cross-checks the reconstructed state against the current `git status`, branch, and worktree before producing the summary. The new agent acts on the handoff, not on raw transcript content.

For **recall by identifier**, the same finder/summarizer pair is used without the repo cross-check (the agent already has its own context).

For **topic search**, a `grep_recall.py` helper scans JSONL files (current session + recent partition) and returns matched segments with surrounding event context.

**Collaboration** runs a small MCP server in each CLI. Claude receives through a bundled background hook; Codex uses its shared daemon and native queue. See [RELAY.md](RELAY.md) for delivery semantics and the trust boundary.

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

## Privacy & limitations

- ACDC reads local session files for recall and handoff. Selected context enters an agent conversation and follows that agent provider's privacy policy. Native transcript content is not sanitized or redacted.
- Each plugin needs local filesystem access to its own session storage (and to the other agent's storage when used for handoff).
- Session storage formats are owned by their respective products; large version changes may require parser updates.
- When multiple sessions match the same name, the skill shows scored candidates and asks.
- If the original session's working directory was moved or deleted, repo-state verification falls back to filesystem checks.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development install, tests, the mirrored-script rule and releases. Report security issues as described in [SECURITY.md](SECURITY.md).

## License

MIT

---

ACDC is part of the [AWITHI](https://github.com/awithi-co) family — *AI with AI*. ACDC = **A**gent **C**ontext **D**elivery **C**hannel — AC ↔ DC, context flowing both ways.
