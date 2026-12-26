"""When the Claude hook commands start Python, and which one."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from process_support import posix_shell

PLUGIN = Path(__file__).parents[1] / "plugins/claude"
sys.path.insert(0, str(PLUGIN / "mcp"))

import lifecycle


@unittest.skipIf(posix_shell("sh") is None, "Git Bash is required on Windows")
class HookLaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.data = self.temp / "plugin data"
        self.data.mkdir()
        self.log = self.temp / "launches"

    def interpreter(self, directory, name="python3"):
        """A stand-in that logs its directory and arguments, and whether stdin arrived."""
        path = self.temp / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'#!/bin/sh\nread -r line\necho "{directory} $2 $line" >>"$LOG"\n',
            encoding="utf-8",
            newline="\n",
        )
        path.chmod(0o755)
        return path

    def record(self, interpreter):
        (self.data / "python").write_text(f"{interpreter}\n", encoding="utf-8", newline="\n")

    def fire(self, event, path=(), data=True):
        """Run every command of the event as Claude Code does; return what they launched."""
        env = {
            **os.environ,
            "PATH": os.pathsep.join([str(self.temp / d) for d in path] or ["/nonexistent"]),
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN),
            "LOG": str(self.log),
        }
        env.pop("CLAUDE_PLUGIN_DATA", None)
        if data:
            env["CLAUDE_PLUGIN_DATA"] = str(self.data)
        self.log.unlink(missing_ok=True)
        hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        for hook in (hook for group in hooks[event] for hook in group["hooks"]):
            result = subprocess.run(
                [*(posix_shell("sh") or ["/bin/sh"]), "-c", hook["command"]],
                input="payload\n", env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.stderr = result.stderr
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_tool_and_turn_events_start_nothing_while_no_message_was_delivered(self):
        self.record(self.interpreter("recorded"))
        self.interpreter("bin")
        for event in ("PostToolUse", "Stop"):
            self.assertEqual(self.fire(event, ["bin"]), [], event)

    def test_a_delivery_makes_the_next_event_watch_again(self):
        self.record(self.interpreter("recorded"))
        (self.data / "rearm-123").touch()
        for event in ("PostToolUse", "Stop"):
            self.assertEqual(self.fire(event), ["recorded watch payload"], event)

    def test_session_and_prompt_events_launch_once_per_command(self):
        self.record(self.interpreter("recorded"))
        self.assertEqual(
            self.fire("SessionStart"), ["recorded start payload", "recorded watch payload"]
        )
        self.assertEqual(self.fire("UserPromptSubmit"), ["recorded watch payload"])
        self.assertEqual(self.fire("SessionEnd"), ["recorded end payload"])

    def test_windows_aliases_are_never_launched(self):
        for name in ("python3", "python"):
            self.interpreter("Microsoft/WindowsApps", name)
        self.interpreter("bin", "python")
        aliases = "Microsoft/WindowsApps"
        self.assertEqual(self.fire("UserPromptSubmit", [aliases, "bin"]), ["bin watch payload"])
        self.assertEqual(self.fire("UserPromptSubmit", [aliases]), [])
        self.assertIn("Python 3.11+", self.stderr)

    def test_a_removed_recorded_interpreter_falls_back_to_path(self):
        recorded = self.interpreter("recorded")
        self.record(recorded)
        self.interpreter("bin")
        self.assertEqual(self.fire("UserPromptSubmit", ["bin"]), ["recorded watch payload"])
        recorded.unlink()
        self.assertEqual(self.fire("UserPromptSubmit", ["bin"]), ["bin watch payload"])

    def test_without_a_data_directory_every_event_still_watches(self):
        self.interpreter("bin")
        self.assertEqual(self.fire("PostToolUse", ["bin"], data=False), ["bin watch payload"])


class PluginDataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data"
        environment = mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_DATA": str(self.data)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_taking_a_marker_leaves_those_of_other_live_clis(self):
        exited = subprocess.Popen([sys.executable, "-c", ""])
        exited.wait()
        other = os.getppid()
        for owner in (os.getpid(), other, exited.pid):
            lifecycle.request_rearm(owner)
        lifecycle.take_rearm(os.getpid())
        self.assertEqual([p.name for p in self.data.iterdir()], [f"rearm-{other}"])

    def test_an_alias_is_not_recorded(self):
        alias = r"C:\Users\a\AppData\Local\Microsoft\WindowsApps\python3.exe"
        with mock.patch.object(sys, "_base_executable", alias, create=True):
            lifecycle.record_interpreter()
        self.assertFalse((self.data / "python").exists())
        lifecycle.record_interpreter()
        recorded = (self.data / "python").read_text(encoding="utf-8").strip()
        self.assertTrue(os.access(recorded, os.X_OK))


if __name__ == "__main__":
    unittest.main()
