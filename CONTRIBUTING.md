# Contributing to ACDC

Thanks for helping. Issues and pull requests are welcome in English or Korean.

## Development install

Install ACDC from this repository instead of Woodstock, so your changes are what the CLIs load. Add this repository (or your fork) as a marketplace with the same commands as in the [README](README.md#quick-start), using `awithi-co/acdc` in place of `awithi-co/woodstock`, and install `acdc@acdc`. Keep only one ACDC installation enabled: disable `acdc@woodstock` while you develop.

After changing a plugin, reload it (`/reload-plugins` in Claude Code) or reopen the CLI.

## Layout

- `plugins/claude/` and `plugins/codex/` are the two plugins. Each is self-contained, because each installs on its own.
- `plugins/*/skills/` holds the skills; `plugins/*/mcp/` holds the collaboration runtime.
- `tests/` holds the unit, MCP and native CLI tests. `RELAY.md` documents the collaboration runtime.

## Mirrored scripts

Shared helpers are copied, not symlinked, because a plugin install ships a directory tree. Every file under `mcp/` and `skills/*/scripts/` must be identical between `plugins/claude/` and `plugins/codex/` (files are matched by name, because the handoff skills are named differently on each side). When you fix one, apply the same change to its copy. `tests/test_mirror_copies.py` fails if the copies drift apart.

## Tests

From the repository root:

```sh
python3 -m unittest discover -s tests -q
npm ci --ignore-scripts --prefix tests/mcp
npm test --prefix tests/mcp
```

CI runs the same commands on every push and pull request. Native CLI probes and the opt-in real-model test are described in [tests/README.md](tests/README.md); the real-model test consumes Claude and Codex tokens, so run it only when you mean to.

## Pull requests

- Keep one change per pull request, and describe the user-visible effect first.
- Commit messages follow the `type: summary` form (`feat`, `fix`, `docs`, `chore`, `refactor`, `test`).
- Do not attach private session logs or transcripts. They are not sanitized.

## Releasing

Woodstock installs from `main`, so every merge that changes `plugins/` is a release and needs a new version; otherwise installed copies may not update. Write changes under `## Unreleased` in `CHANGELOG.md`, then run:

```sh
python3 scripts/bump_version.py 0.8.0
```

It updates all six version declarations and dates the changelog entry. `tests/test_versions.py` fails if they drift apart. Bump the minor version for new features or breaking changes while on 0.x, and the patch version for fixes. Tag the release (`v0.8.0`) after it merges, so the GitHub Releases page matches the changelog.

Changes that touch only documentation or tests need no version bump.
