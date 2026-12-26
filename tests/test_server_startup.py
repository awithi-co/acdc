"""The relay MCP server starts as each CLI launches it and answers over stdio."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

from process_support import share_directory

PLUGINS = Path(__file__).parents[1] / "plugins"


@unittest.skipUnless(shutil.which("uv"), "uv launches the MCP server")
class ServerStartupTests(unittest.TestCase):
    def test_both_plugins_complete_the_mcp_handshake_and_exit_on_eof(self):
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent), tempfile.TemporaryDirectory() as temp:
                config = json.loads((PLUGINS / agent / ".mcp.json").read_text(encoding="utf-8"))
                relay = config["mcpServers"]["relay"]
                args = [
                    a.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGINS / agent))
                    for a in relay["args"]
                ]
                data = Path(temp) / "data"
                server = subprocess.Popen(
                    [shutil.which(relay["command"]), *args],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env={
                        **os.environ,
                        "ACDC_RELAY_DIR": str(Path(temp) / "relay"),
                        "CLAUDE_PLUGIN_DATA": str(data),
                    },
                )
                # A hung server must fail the test, not block readline forever.
                watchdog = threading.Timer(180, server.kill)
                watchdog.start()
                try:
                    reply = self.exchange(server, 1, "initialize", {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "startup-test", "version": "1"},
                    })
                    self.assertEqual(reply["result"]["serverInfo"]["name"], "acdc-relay")
                    self.send(server, {"jsonrpc": "2.0", "method": "notifications/initialized"})
                    tools = self.exchange(server, 2, "tools/list", {})["result"]["tools"]
                    self.assertIn("connect_peer", [tool["name"] for tool in tools])
                    server.stdin.close()
                    self.assertEqual(server.wait(timeout=30), 0)
                finally:
                    watchdog.cancel()
                    if server.poll() is None:
                        server.kill()
                        server.wait()
                    stderr = server.stderr.read().decode("utf-8", "replace")
                    server.stdout.close()
                    server.stderr.close()
                self.assertNotIn("Traceback", stderr)
                self.assertEqual((data / "python").exists(), agent == "claude")
                if agent == "claude":
                    # Hooks run this interpreter directly, outside uv's environment.
                    recorded = (data / "python").read_text(encoding="utf-8").strip()
                    code = "import sys; sys.exit(sys.version_info < (3, 11))"
                    self.assertEqual(subprocess.run([recorded, "-c", code]).returncode, 0)

    @unittest.skipUnless(shutil.which("node"), "node stands in for the CLI")
    def test_a_shared_runtime_directory_is_a_tool_error_and_not_a_failed_start(self):
        packages = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}
        for agent, package in packages.items():
            with self.subTest(agent=agent), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "relay"
                share_directory(root)
                cli = Path(temp) / "node_modules" / package / "cli.js"
                cli.parent.mkdir(parents=True)
                cli.write_text(
                    "const r=require('child_process').spawnSync(process.argv[2],"
                    "process.argv.slice(3),{stdio:'inherit'});process.exit(r.status)\n"
                )
                server = subprocess.Popen(
                    [shutil.which("node"), str(cli), shutil.which("uv"), "run", "--locked",
                     "--script", str(PLUGINS / agent / "mcp/server.py"), "--agent", agent],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env={**os.environ, "ACDC_RELAY_DIR": str(root), "PLUGIN_ROOT": str(PLUGINS / agent)},
                )
                watchdog = threading.Timer(180, server.kill)
                watchdog.start()
                try:
                    self.exchange(server, 1, "initialize", {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "startup-test", "version": "1"},
                    })
                    self.send(server, {"jsonrpc": "2.0", "method": "notifications/initialized"})
                    self.assertTrue(self.exchange(server, 2, "tools/list", {})["result"]["tools"])
                    call = {"name": "list_peers", "arguments": {}}
                    result = self.exchange(server, 3, "tools/call", call)["result"]
                    self.assertTrue(result["isError"])
                    self.assertIn(str(root), result["content"][0]["text"])
                    server.stdin.close()
                    self.assertEqual(server.wait(timeout=30), 0)
                finally:
                    watchdog.cancel()
                    if server.poll() is None:
                        server.kill()
                        server.wait()
                    server.stdout.close()
                    server.stderr.close()

    def send(self, server, message):
        server.stdin.write(json.dumps(message).encode() + b"\n")
        server.stdin.flush()

    def exchange(self, server, request_id, method, params):
        # The first run may download the locked dependencies.
        self.send(server, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        line = server.stdout.readline()
        self.assertTrue(line, server.stderr.read().decode("utf-8", "replace") if server.poll() is not None else "no reply")
        return json.loads(line)


if __name__ == "__main__":
    unittest.main()
