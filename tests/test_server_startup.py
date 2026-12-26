"""The relay MCP server starts as each CLI launches it and answers over stdio."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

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
