"""Sessions find the CLI that owns them, however it was installed, and stop helpers cleanly."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from process_support import SOCKET_TMP

MCP = Path(__file__).parents[1] / "plugins/claude/mcp"


def load_session():
    if str(MCP) not in sys.path:
        sys.path.insert(0, str(MCP))
    spec = importlib.util.spec_from_file_location("owner_session", MCP / "session.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, sys.modules["lifecycle"]


class AgentProcessTests(unittest.TestCase):
    def setUp(self):
        _, self.lifecycle = load_session()

    def recognized(self, name, agent, command=""):
        with patch.object(self.lifecycle, "command_line", return_value=command):
            return self.lifecycle.is_agent_process(1234, name, agent)

    def test_native_binaries(self):
        self.assertTrue(self.recognized("claude", "claude"))
        self.assertTrue(self.recognized("codex", "codex"))
        self.assertTrue(self.recognized("codex-x86_64-pc-windows-msvc", "codex"))
        self.assertTrue(self.recognized("codex-x86_64-un", "codex"))  # Linux truncates comm.
        self.assertFalse(self.recognized("codex", "claude"))
        self.assertFalse(self.recognized("claude-x", "codex"))

    def test_npm_installs_run_under_node(self):
        claude = r'"C:\Program Files\nodejs\node.exe" C:\Users\u\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\cli.js'
        codex = "node /usr/lib/node_modules/@openai/codex/bin/codex.js"
        self.assertTrue(self.recognized("node", "claude", claude))
        self.assertTrue(self.recognized("node", "codex", codex))
        self.assertFalse(self.recognized("node", "codex", claude))
        self.assertFalse(self.recognized("node", "claude", "node server.js"))
        self.assertFalse(self.recognized("python", "claude", claude))

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_node_hosted_claude_code_owns_its_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            entry = Path(temp) / "node_modules/@anthropic-ai/claude-code/cli.js"
            entry.parent.mkdir(parents=True)
            entry.write_text(
                "const r=require('child_process').spawnSync(process.argv[2],"
                "process.argv.slice(3),{stdio:'inherit'});process.exit(r.status)\n"
            )
            probe = (
                "import os,sys\n"
                f"sys.path.insert(0,{str(MCP)!r})\n"
                "from lifecycle import owner_pid\n"
                "print(owner_pid('claude'), os.getppid())\n"
            )
            result = subprocess.run(
                [shutil.which("node"), str(entry), sys.executable, "-c", probe],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            owner, node = result.stdout.split()
            self.assertEqual(owner, node)


@unittest.skipUnless(shutil.which("uv"), "uv provides the helper's websockets dependency")
class DiscoveryStopTests(unittest.IsolatedAsyncioTestCase):
    async def test_upgrade_stops_the_helper_through_its_own_cleanup(self):
        session, lifecycle = load_session()
        with tempfile.TemporaryDirectory(dir=SOCKET_TMP) as temp:
            relay = Path(temp) / "relay"
            empty = Path(temp) / "bin"
            empty.mkdir()
            owner = os.getpid()
            # No codex on PATH: the helper waits for a daemon, retrying every second.
            env = {**os.environ, "ACDC_RELAY_DIR": str(relay), "PATH": str(empty)}
            # uv relays the helper's exit status, which shows whether it was forced.
            helper = subprocess.Popen(
                [shutil.which("uv"), "run", "--no-project", "--quiet",
                 "--with", "websockets==15.0.1", "python", str(MCP / "session.py"),
                 "discover", "--agent", "codex", "--data", json.dumps({"owner_pid": owner})],
                env=env,
                stdin=subprocess.DEVNULL,
            )
            try:
                marker = relay / f"codex-{owner}.discovery.json"
                for _ in range(1500):  # The first run may download websockets.
                    pid = (lifecycle.read_record(marker) or {}).get("pid")
                    if pid:
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(lifecycle.alive(pid))
                started = time.monotonic()
                self.assertTrue(await lifecycle.stop_discovery(relay, owner, pid))
                # Before the forced fallback, and through the helper's finally block.
                self.assertLess(time.monotonic() - started, 3)
                self.assertEqual(helper.wait(timeout=5), 0)
                self.assertFalse(marker.exists())
                self.assertFalse(lifecycle.discovery_stop_path(relay, owner).exists())
            finally:
                if helper.poll() is None:
                    helper.kill()
                    helper.wait()


if __name__ == "__main__":
    unittest.main()
