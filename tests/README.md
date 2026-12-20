# Verification

From the repository root:

```sh
python3 -m unittest discover -s tests -q   # `python` on Windows
npm ci --ignore-scripts --prefix tests/mcp
npm test --prefix tests/mcp
```

The unit suite runs on Linux, macOS and Windows; on Windows the shell-script tests need Git for Windows. The Node MCP contract test runs on Linux, where `process.title` is reported as the process name.

Native CLI integration (Linux and macOS) uses temporary homes, the installed plugin and a local mock model. It does not call paid model APIs. Install the supported CLI versions and `uv` first:

```sh
python3 tests/native_auto_connect_probe.py pair --blank --check-multi
python3 tests/native_auto_connect_probe.py claude --automatic --reload-plugin
python3 tests/native_auto_connect_probe.py pair --no-daemon --check-multi
python3 tests/native_auto_connect_probe.py codex --automatic --no-daemon
```

`--no-daemon` launches Codex with its embedded server, as terminal hosts such as Orca do. The Codex run also checks that a message for a just-closed CLI is refused and that resuming the session runs nothing stale.

The real-model E2E is explicitly opt-in and consumes authenticated Claude and Codex tokens:

```sh
ACDC_RUN_PAID_TESTS=1 python3 tests/live_pair_evidence_probe.py
```

It copies local authentication into mode-0600 files in disposable homes, never targets existing user sessions, and removes temporary storage on exit. Only the initiating agent receives the collaboration request. Assertions require original-request evidence, two actual round trips, disconnect and summary, with no shell/file-edit calls by the models. Do not attach private native session logs to public results.

Shared helpers are shipped as copies because plugins install independently; mirror tests require identical contents. Both Codex manifest formats remain intentionally present: the supported CLI consumes legacy environment forwarding as well as the modern installation metadata.
