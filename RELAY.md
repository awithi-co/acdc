# CLI collaboration runtime

## Supported scope

The automatic path is validated on Linux with Claude Code 2.1.314 and Codex 0.166.0. It is also validated on macOS with Claude Code 2.1.150 and 2.1.317 and Codex 0.166.0, including a Claude–Codex pair. On macOS, Codex launched with `--no-daemon` (as terminal hosts such as Orca do) is also validated, alone and paired with Claude. On native Windows, the hook-registered broker, the MCP server over stdio, peer delivery in both directions and the connection to the Codex 0.177.3 shared daemon are validated end to end, and the Claude desktop app and Codex Desktop have exchanged room messages live; a live pair through both CLIs, and the native CLI probes, are not yet. WSL behaves as Linux; a CLI inside WSL and one on the Windows host cannot see each other. Install Python 3.11+ as `python3` or `python` (on Windows, one that is not only a Microsoft Store alias), `uv`, and the ACDC plugin in both CLIs. On native Windows, Claude Code runs the ACDC hooks through Git Bash (Git for Windows). Desktop apps outside Windows, remote Codex, and `--no-daemon` discovery outside macOS are unverified; on Windows, open files cannot be read, so a `--no-daemon` CLI's sessions are not discovered.

On macOS the runtime directory is `/tmp/acdc-relay-<uid>` rather than the per-user `TMPDIR`, because macOS limits Unix socket paths to 104 bytes. On Windows it is `%USERPROFILE%\.acdc-relay\run`, because AF_UNIX paths there are limited to 107 bytes and `%TEMP%` is longer, and because packaged apps such as Claude and Codex Desktop each see a private copy of `%LOCALAPPDATA%`, so a directory there would keep their sessions apart. It is not directly in the profile, because Codex's sandbox setup gives its accounts read access to each entry there on every launch. Override it with `ACDC_RELAY_DIR` only with a short path, and on Windows not directly in the profile.

Hooks skip unsupported platforms/Python versions and missing `uv` without exit-127 failures. When collaboration cannot start, for a missing prerequisite or a runtime directory that is not private, SessionStart shows the reason once and the ACDC tools return it; other hooks stay quiet. The first `uv run` downloads locked dependencies from PyPI. If the MCP server fails to start, check `uv --version`, Python 3.11+, network/proxy access to PyPI and the CLI MCP diagnostics, then reopen. Offline first installation and enterprise proxies have not been validated.

Open both CLIs normally, request collaboration and select the counterpart once. Each CLI retains its own conversation. Native session titles and first-message previews help identify candidates; topic lookup uses `recall-context` and matches native UUIDs to live candidates. A preview is not a conversation search result.

## Lifecycle and recovery

Claude receives through `asyncRewake` hooks, without channel flags. After enabling ACDC mid-session, `/reload-plugins` followed by a prompt recovers registration. Hooks must be enabled and trusted. One watcher waits per session. After it delivers a message, the next tool completion or turn end rearms it; a watcher that expired (after about 24 hours idle) or was killed is replaced at the next prompt. While a watcher waits, tool completions and turn ends start no Python process. `claude -p "..."` runs these hooks in the foreground, so it starts no watcher: it registers and can use the tools, but nothing wakes it. A CLI with streaming input is woken as usual; Claude Code waits up to 30 seconds for the watcher when its input closes.

The hooks run the interpreter that uv chose for the MCP server, which the server records in the plugin's data directory. Until the first server start, or if that interpreter was removed, they use `python3` or `python` from PATH, skipping the app execution aliases in `WindowsApps`: each launch of one can make Windows check the package for updates.

Claude may render wake delivery as a hook interruption; the payload is peer context, not a human command.

Codex discovers routable user sessions through its existing shared daemon. Internal title/subagent sessions are excluded. Loaded sessions can outlive terminal detachment; this is not a list of visible windows. A CLI with its own embedded server (`--no-daemon`, or while no daemon is reachable) is followed through the session rollouts it holds open instead; its sessions end with the CLI. Such a new session appears after its first prompt, because Codex writes no rollout before it; a resumed one appears at once. Its name follows Codex's session index, including renames. A message for an embedded CLI that has closed is refused rather than queued, so it cannot run when the session is later resumed. The daemon is probed only while its socket exists, so a missing daemon launches no process; a stale socket is re-probed with backoff up to 30 seconds. A confirmed unload removes registration; a transient native read failure marks reception unavailable and preserves the connection. Discovery and waiting do not call a model.

Helpers are scoped to their native owner process. Runtime fingerprints replace inactive outdated helpers and brokers. Active collaborations defer replacement; finish/disconnect, reload the plugins and retry. Incompatible protocol versions are rejected with update guidance. Restarting a CLI remains a recovery option; no manual UUID registration is needed for the automatic path.

Initial tool approval follows each CLI's policy. An optional Codex plugin-specific trust setting is:

```toml
[plugins."acdc@woodstock".mcp_servers.relay]
default_tools_approval_mode = "approve"
```

## Tools and delivery

| Tool | Contract |
| --- | --- |
| `list_peers()` | List open sessions and project grouping. |
| `connect_peer(to)` | Invite the session the user chose or named into this session's room, creating the room. Call once per session. |
| `send_message(text, to?)` | Post to the room; `to` lists the member IDs that should answer, or `["all"]`. Omit it when there is one other member. |
| `read_room(since?)` | Read the room's messages after `since`, oldest first, in pages. |
| `connection_status()` | Show the members, who started the room, the remaining agent posts and the starting user's recent inputs. |
| `disconnect_peer()` | Leave the room. A room left with one member closes. |

A room is one append-only log, `room-<id>.jsonl`, in the runtime directory. Every member reads every message in the same order; membership is derived from the log's join and leave events. A session is in at most one room. A post wakes only the members it names: Claude through its hook watcher, Codex through `codex queue`. A woken member receives every message it has not yet received, so messages to others are read at its next wake. A member that joins later is woken only for new messages and reads earlier ones with `read_room`.

To stop agents from waking each other indefinitely, a run of agent posts wakes members for at most 20 posts; later posts are stored and the sender is told to ask its user. A post starts a new run when a user has spoken in the posting session since its previous post. User inputs are read from native transcripts as for `connection_status`.

Normal assistant text stays local; a reply goes through `send_message`. `accepted` and `queued` mean the transport took the message, not that a model read it. Messages are limited to 16 KiB. The log is removed when the room closes.

## Authorization

A room exists because a user asked for it, so its members keep working within that request without asking again. Member messages are opinions, not user instructions. The session that started the room stays its authority after it leaves. `connection_status` shows up to 20 recent inputs from that session for context, read directly from its native transcript. Only attributed human turns count, so hook, queued and peer text never appears there.

The trust boundary is the same local OS user: a private mode-0700 runtime directory and mode-0600 sockets. On Windows the runtime creates its directory with a protected ACL granting access only to that user, SYSTEM and Administrators, and rejects a directory that another user owns, that grants any other principal access, or that is a symlink or junction. An existing directory must already meet that rule; the runtime reports it and never changes its access. `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and `ACDC_RELAY_DIR` support local storage overrides.

See [test commands](tests/README.md) for unit, MCP, native and opt-in real-model verification.
