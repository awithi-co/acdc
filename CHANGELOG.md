# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.8.2 — 2026-12-27

### Upgrading

- On Windows the runtime directory moved, so sessions on an earlier version and on this one do not see each other. Update both plugins and start new sessions. The files directly in `%USERPROFILE%\.acdc-relay` are no longer used and can be deleted once older sessions are closed.

### Fixed

- On Windows with Codex's sandbox enabled, sessions register again. The runtime directory is now `%USERPROFILE%\.acdc-relay\run`. Codex's sandbox setup gives its accounts read access to each entry directly in the profile, again on every launch, so ACDC's check for a private directory refused the old location: every Claude Code hook failed without a visible error, and the MCP server of new Codex sessions exited at startup. The check is unchanged; the new directory takes no part in access granted above it.
- On Windows the runtime directory is private from the moment it exists. The two SessionStart hooks run at once, and one could refuse the directory that the other was still restricting.
- `claude -p "..."` no longer stops before its prompt. Claude Code runs `asyncRewake` hooks in the foreground for a single prompt, so it waited for the watcher. Such a session still registers and can use the tools, but starts no watcher.
- A session that cannot collaborate says why: SessionStart shows the reason once, the other hooks stay quiet, and the ACDC tools return it. Missing prerequisites are shown the same way; before, they were written where Claude Code shows nothing.

## 0.8.1 — 2026-12-27

### Fixed

- Claude Code hooks no longer start Python on every tool completion and turn end. Those events now start it only after a delivered message, to wait for the next one; the check itself is done by the shell without a new process. Before, each event launched Python twice, once only to test that it runs.
- On Windows hooks never run Python through an app execution alias (`WindowsApps`). Each launch of one could make Windows check the Python package for updates, and hooks did so on every tool call. Hooks use the interpreter uv chose for the MCP server, recorded when the server starts, and otherwise search PATH without the aliases.

### Changed

- A watcher that expired or was killed is replaced at the next prompt rather than at the next tool completion.
- If a Microsoft Store alias is the only Python on the machine, collaboration hooks report the missing prerequisite instead of using it.

## 0.8.0 — 2026-12-21

### Upgrading

- Start new Claude Code sessions after updating. A session that was open during the update runs the new hooks but keeps the MCP server it started with, so its ACDC tools stay on the old version; on Windows that version does not start at all.

### Added

- Rooms: any number of Claude Code and Codex sessions, including two of the same kind, discuss in one room. A room is one append-only log in the runtime directory, so every member reads every message in the same order and membership cannot disagree with the log. `connect_peer` invites one session at a time; `send_message(to=[...])` names who should answer, and only they are woken; `read_room` pages through the history for members that join late.
- Agents cannot wake each other indefinitely: a run of agent posts wakes members for at most 20 posts until a user speaks in the posting session.
- Collaboration with Codex launched with `--no-daemon`, as terminal hosts such as Orca do. Without the shared daemon, discovery follows the session rollouts the CLI holds open (Linux `/proc`, macOS libproc), with the session name from Codex's session index (renames included) and the first prompt as preview. A new session appears after its first prompt; a resumed one appears at once.
- CLI collaboration on native Windows and WSL. Every operating-system difference sits in one module, `mcp/platform_compat.py`: file locks (`fcntl` or `msvcrt`), process liveness, parent and command line (`/proc`, `ps` or Win32), detached helpers, termination signals, the private runtime directory and Unix sockets. Windows keeps the same transport, AF_UNIX socket files, reached through Winsock because CPython does not expose that family there.
- On Windows the runtime directory is created with an owner-only ACL, and an existing one is accepted only if its owner and ACL admit no other user. Mode bits do not describe Windows access, and the profile's inherited ACL may grant other accounts (for example sandbox users) access.
- The owning CLI is also recognized when it runs as `node` with the Claude Code or Codex npm entry script, or as a platform-suffixed Codex binary.
- Tests for the compatibility module and an MCP handshake test that starts each plugin's server as its CLI does. CI runs the unit suite on Linux, macOS and Windows.

### Changed

- The relay protocol is now version 3; sessions on an older version are rejected with update guidance. A two-session collaboration works as before, as a room with two members.
- The Codex daemon is probed only while its socket exists, instead of launching `codex` every second while it is missing; a stale socket is re-probed with backoff up to 30 seconds, and a `--no-daemon` CLI is never probed. Ten CLIs without a daemon went from about 9.7 `codex` launches per second and 8–10% of a CPU core to none and about 1.5%, mostly startup.
- On macOS, process liveness and open files are read through libproc instead of spawning `ps`.
- Claude no longer keeps received messages in broker memory; the room's log holds them, so a watcher that dies leaves them unread.

### Fixed

- On Windows the runtime directory is `%USERPROFILE%\.acdc-relay` instead of `%LOCALAPPDATA%\acdc-relay`. Packaged apps, including Claude and Codex Desktop, each see a private copy of `%LOCALAPPDATA%`, so sessions started by different apps never found each other, and socket files there could be neither reached nor removed from another process.
- Codex Desktop threads register themselves on their first ACDC tool call, because Desktop runs its own app-server instead of the shared daemon that discovery reads.
- A message for a Codex CLI that has just closed is not queued, so it no longer runs when the session is later resumed; the sender sees the recipient as unreachable.
- The relay MCP server no longer exits at startup on Windows with `ModuleNotFoundError: No module named 'fcntl'`.
- Child processes no longer inherit the MCP server's stdin. On Windows a `git` child blocked on the protocol pipe and hung `list_peers`.
- On Windows the Codex CLI installed by npm is run through its Node entry point rather than its `.cmd` shim, so peer text never passes through `cmd.exe` parsing.
- Hooks use `python` when `python3` is missing or is only the Windows Store alias.
- Hook payloads, peer messages and skill script output are UTF-8 regardless of the console code page.
- A discovery helper being replaced is first asked to stop through a request file, so it retires its brokers itself; it is forced only if it does not stop within three seconds (on Windows forcing skips its cleanup).
- On Windows a process the user may not open counts as exited, as on POSIX, and the socket server keeps accepting after a transient accept error.
- Brokers and discovery helpers register by their own ID and PID, so a launcher process in between (a Windows venv interpreter) no longer breaks registration or upgrades.
- `recall-context` escapes the working directory as Claude Code does (every non-alphanumeric character becomes `-`) and recognizes Windows paths.
- Repository files are checked out with LF line endings, so `okf_check.sh` runs under Git Bash and every platform hashes the same runtime bytes.

## 0.7.1 — 2026-11-09

### Removed

- The Codex plugin's SessionStart/SessionEnd hooks. Codex never loaded them: a plugin with a root `plugin.json` is read as an agent plugin, and Codex 0.167 skips hooks for that format. Session registration already runs through the Codex app-server discovery loop, which calls the same start/end handlers, so behavior is unchanged and no `/hooks` approval is asked for.

## 0.7.0 — 2026-11-03

### Added

- CLI collaboration on macOS. Hooks accept macOS, process liveness and helper identity fall back to `ps` where `/proc` is missing, and the runtime directory is `/tmp/acdc-relay-<uid>` so socket paths fit macOS's 104-byte limit. The protocol is unchanged, so 0.6.0 sessions still connect.

### Fixed

- Tests and the native CLI probe run on macOS: short socket directories, `ps`/`lsof` instead of `/proc`, resolved `/tmp` paths, a pre-approved probe API key and cleanup of Codex updater processes.

## 0.6.0 — 2026-11-01

### Changed

- A connection the user asked for is the authorization. Agents no longer re-verify evidence before each reply, and long conversations no longer stall on `incomplete_user_history`.
- `connection_status` returns the initiating user's recent inputs as plain text for context, replacing hash-pinned references and evidence states.
- Peer messages carry a one-line notice and only the sender's name and agent, cutting fixed overhead from about 2,300 to about 200 characters.
- Connections compare only the protocol version, now 2. Update and reload both plugins.
- Shorten the collaborate skill and MCP instructions.

### Removed

- The legacy explicit runtime: `scripts/channel_runtime.py`, `ACDC_CODEX_REMOTE`, `ACDC_PEER_NAME`, the Claude channel path and the `register_peer` tool.
- Connection tokens, readiness states, delivery caps and duplicate validation inside the same-user runtime.

### Fixed

- Unknown transcript record shapes are skipped instead of disabling evidence for the whole session.

## 0.5.1 — 2026-11-01

### Fixed

- Keep discovery helpers and brokers in a stable private runtime directory when plugin installation replaces its cache directory.
- Avoid eagerly reading a removed launch directory when the native session already supplies its project path.
- Require native title/readiness convergence before starting the real-model E2E, and exercise remote Woodstock installations.

## 0.5.0 — 2026-10-31

### Added

- Connect existing Claude Code and Codex CLI sessions with one counterpart selection, native session titles and scoped MCP replies.
- Read original human requests independently from native transcripts, including long image-heavy sessions. Expose unavailable, changed, truncated and incomplete evidence explicitly.
- Recover Claude registration after mid-session plugin activation and retain Codex connections through transient discovery failures.
- Upgrade inactive runtime helpers safely, defer upgrades during active collaborations, and reject incompatible runtime pairs.
- Add isolated native CLI probes, an explicitly opt-in real-model E2E, and automated contract tests.

### Changed

- Separate native transport, process lifecycle and bounded transcript reading for maintainability.
- Refresh locked runtime and test dependencies and check their published advisories in CI.
- Distribute the CLI collaboration release through Woodstock with a pinned source version.

### Supported scope

- Validated on Linux with Claude Code 2.1.314 and Codex 0.166.0. Desktop, macOS, remote Codex and `--no-daemon` automatic discovery remain unverified.

## 0.3.0 — 2026-09-16

### Added

- **Knowledge continuity: `okf-write` and `okf-distill`.** Recall keeps context
  alive within a session's lifetime; these two skills write what should outlive
  it. `okf-write` authors and validates documents in an Open Knowledge Format
  v0.2 bundle. `okf-distill` reads finished Claude Code and Codex sessions
  through the existing finders and summarizers and extracts exactly three node
  types — `Decision`, `Lesson`, `Concept`. There is deliberately no
  "current state" node: a record of where the work stands is false within days,
  while the decision that produced it stays true.
- **Self-contained bundle checker.** `okf_check.sh` vendors the okf-conformance
  validator and graph renderer (MIT © WitsCode) with two local patches —
  percent-decoded link destinations, and links inside code fences ignored — so
  the skill needs only `node`, no second checkout and no network. It scopes the
  bundle to what git tracks and validates a staged copy, leaving the real bundle
  untouched apart from `okf-graph.html` under `--graph`.
- **`.acdc/okf.json`** records the bundle path for a repository, so neither
  skill has to ask twice.

## 0.2.0 - 2026-09-15

### Added

- **Segment-aware Codex rollout summarizer.** A Codex rollout file is not
  necessarily one working session: resuming can fork a thread and replay the
  ancestor's entire history into the new file, and a single thread id
  accumulates work across days under changing names. `summarize_codex_rollout.py`
  now maps a rollout with `--segments` (lineage via `forked_from_id` and embedded
  `session_meta`, inherited-replay detection, idle-gap segmentation with a
  3-hour default tunable through `--gap-hours`) and summarizes one working
  session with `--segment N|last`. The `resume-codex-session` and
  `recall-session` skills map segments before reading, so a handoff carries the
  session the user actually meant instead of several conflated ones.
- **Mirror-copy test.** The two plugins ship copies of the shared scripts rather
  than symlinks, because plugin installation copies the directory tree. Nothing
  caught a one-sided edit before; `tests/test_mirror_copies.py` now asserts the
  copies are byte-identical, matched by script basename.

### Fixed

- **Session lookup by name no longer returns nothing when ripgrep is missing.**
  `find_claude_session.py` shelled out to `rg` and swallowed the resulting
  `OSError`, so on a machine without ripgrep on `PATH` every name lookup
  silently reported zero candidates. The search backend is now chosen with
  `shutil.which("rg")` and falls back to an equivalent pure-Python scan of the
  same json/jsonl files when ripgrep is unavailable or exits abnormally.
- **Name lookup through ripgrep works on Windows and with non-ASCII transcripts.**
  ripgrep output was split on `:`, so a Windows path such as `C:\Users\...` lost
  everything after the drive letter and every match was discarded; a lone search
  root that is a file (`history.jsonl` only) printed no path at all; and output
  was decoded with the locale encoding, which crashed on non-ASCII session names
  under a non-UTF-8 locale. ripgrep now runs with `--with-filename --null` and its
  output is decoded as UTF-8.

### Changed

- **Test suite is stable on a fresh clone.** Scope selection (`--days`/`--since`)
  filters transcripts by mtime, which git does not preserve, so three scope tests
  failed on every fresh clone. Fixture mtimes are now pinned in `setUp`;
  assertions are unchanged. `python3 -m unittest discover -s tests` is green.

## 0.1.0 - 2026-04-26

### Added

- Initial release: cross-agent session handoff between Claude Code and Codex.
- Claude Code plugin with `recall-context`, `recall-session`, and
  `resume-codex-session` skills.
- Codex plugin with `recall-context`, `recall-session`, and
  `resume-claude-session` skills.
