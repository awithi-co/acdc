# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Include the ACDC version, your OS, the Claude Code and Codex versions, and the steps to reproduce.

## What ACDC trusts

- **Session storage.** Recall and handoff read `~/.claude` and `~/.codex` (or `CLAUDE_CONFIG_DIR` and `CODEX_HOME`) and never write to them. Transcript content is not sanitized before it enters an agent conversation.
- **Collaboration.** Sessions exchange messages over Unix sockets in a private runtime directory (mode 0700, sockets mode 0600) owned by the same OS user. Any process running as that user can reach the sockets; ACDC does not defend against it.
- **Peer messages** are delivered as context from another agent, not as user instructions. The agent receiving them decides what to act on.
- **Network.** Recall and handoff make no network calls. The collaboration runtime downloads its locked dependencies from PyPI on its first `uv run`.

See [RELAY.md](RELAY.md#authorization) for the authorization model.
