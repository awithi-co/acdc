"""A plugin reload updates inactive runtimes without killing an active pair."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest.mock import patch

from process_support import cleanup_temporary, SOCKET_TMP

MCP = Path(__file__).parents[1] / "plugins/claude/mcp"
# Stands in for the helper while keeping its arguments, so the command-line
# identity check still applies; reports its working directory when asked.
SLEEPER = (
    "import os,time\n"
    "p=os.environ.get('ACDC_TEST_CWD_FILE')\n"
    "p and open(p,'w').write(os.getcwd())\n"
    "time.sleep(120)\n"
)


class RuntimeUpgradeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sys.path.insert(0, str(MCP))
        self.addCleanup(sys.path.remove, str(MCP))
        spec = importlib.util.spec_from_file_location(
            "upgrade_session", MCP / "session.py"
        )
        self.session = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.session)
        self.tmp = tempfile.TemporaryDirectory(dir=SOCKET_TMP)
        self.addCleanup(cleanup_temporary, self.tmp)
        self.root = Path(self.tmp.name)
        self.relay = self.root / "relay"
        sys.modules["platform_compat"].make_private_dir(self.relay)
        script = self.root / "old/mcp/session.py"
        script.parent.mkdir(parents=True)
        script.write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
        self.old = subprocess.Popen(
            [
                sys.executable,
                str(script),
                "discover",
                "--agent",
                "codex",
                "--data",
                json.dumps({"owner_pid": os.getpid()}),
            ]
        )
        self.addCleanup(self.stop_process, self.old)
        self.marker = self.relay / f"codex-{os.getpid()}.discovery.json"
        self.marker.write_text(
            json.dumps(
                {
                    "pid": self.old.pid,
                    "runtime_id": "old",
                }
            )
        )
        lifecycle = sys.modules["lifecycle"]
        spawn = lifecycle.spawn_detached
        self.wrapper = patch.object(
            lifecycle,
            "spawn_detached",
            lambda argv, cwd: spawn([argv[0], "-c", SLEEPER, *argv[1:]], cwd),
        )
        self.env = patch.dict(
            os.environ,
            {"ACDC_RELAY_DIR": str(self.relay), "CODEX_HOME": str(self.root / "codex")},
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def stop(self, pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, 0)
        except OSError:  # Not a child, or a PID rather than a handle on Windows.
            pass

    def stop_process(self, process):
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)

    async def test_reused_unrelated_pid_does_not_block_recovery_or_get_signaled(self):
        marker = json.loads(self.marker.read_text())
        marker.update(pid=os.getpid(), runtime_id=self.session.RUNTIME_ID)
        self.marker.write_text(json.dumps(marker))
        with (
            patch.object(self.session, "owner_pid", return_value=os.getpid()),
            self.wrapper,
            warnings.catch_warnings(),
        ):
            warnings.simplefilter("ignore", ResourceWarning)
            await self.session.ensure_codex_discovery()
        current = json.loads(self.marker.read_text())
        self.addCleanup(self.stop, current["pid"])
        self.assertNotEqual(current["pid"], os.getpid())

    async def test_helper_upgrade_does_not_depend_on_launcher_cwd(self):
        reported = self.root / "helper-cwd"
        with (
            patch.object(self.session, "owner_pid", return_value=os.getpid()),
            patch.object(os, "getcwd", side_effect=FileNotFoundError),
            patch.dict(os.environ, {"ACDC_TEST_CWD_FILE": str(reported)}),
            self.wrapper,
            warnings.catch_warnings(),
        ):
            warnings.simplefilter("ignore", ResourceWarning)
            await self.session.ensure_codex_discovery()
        current = json.loads(self.marker.read_text())
        self.addCleanup(self.stop, current["pid"])
        for _ in range(250):
            if reported.exists() and reported.read_text():
                break
            await asyncio.sleep(0.02)
        self.assertEqual(Path(reported.read_text()).resolve(), self.relay.resolve())

    async def test_reload_replaces_old_helper_and_records_current_fingerprint(self):
        # Wrapper stands in for the external child process only. The upgrade,
        # PID validation/termination and on-disk registration are real.
        with (
            patch.object(self.session, "owner_pid", return_value=os.getpid()),
            self.wrapper,
            warnings.catch_warnings(),
        ):
            warnings.simplefilter("ignore", ResourceWarning)
            await self.session.ensure_codex_discovery()
        current = json.loads(self.marker.read_text())
        self.addCleanup(self.stop, current["pid"])
        self.assertNotEqual(current["pid"], self.old.pid)
        self.assertEqual(current["runtime_id"], self.session.RUNTIME_ID)
        self.assertFalse(self.session.alive(self.old.pid))

    async def test_reload_defers_upgrade_while_a_pair_is_active(self):
        a = self.session.SessionRelay(
            self.relay,
            "codex",
            self.tmp.name,
            "11111111-1111-1111-1111-111111111111",
            os.getpid(),
        )
        b = self.session.SessionRelay(
            self.relay,
            "claude",
            self.tmp.name,
            "22222222-2222-2222-2222-222222222222",
            os.getpid(),
        )
        await a.start()
        await b.start()
        self.addAsyncCleanup(a.close)
        self.addAsyncCleanup(b.close)
        await a.connect(b.id)
        with patch.object(self.session, "owner_pid", return_value=os.getpid()):
            await self.session.ensure_codex_discovery()
        self.assertEqual(json.loads(self.marker.read_text())["pid"], self.old.pid)
        self.assertTrue(self.session.alive(self.old.pid))
        self.assertEqual(a.connected, b.id)
