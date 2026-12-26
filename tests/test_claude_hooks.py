"""Claude Code's hook commands, run as the CLI runs them, against real brokers.

A node script at Claude Code's npm entry path stands in for the CLI: hooks find it as
their owner, and it starts, waits for and reports hook processes as Claude Code does.
"""

import asyncio
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from process_support import SOCKET_TMP, WINDOWS, cleanup_temporary, posix_shell, share_directory

PLUGIN = Path(__file__).parents[1] / "plugins/claude"
sys.path.insert(0, str(PLUGIN / "mcp"))

import lifecycle
from relay import Relay

A, B = (f"{n}" * 8 + "-aaaa-4aaa-8aaa-" + f"{n}" * 12 for n in (1, 2))

# argv: shell, session ID and the CLI's own arguments. Each stdin line names an event whose
# commands to start; every finished command is reported as one JSON line. SessionEnd exits.
CLI = r"""
const {spawn} = require('child_process'), fs = require('fs');
const [shell, session, plugin] = process.argv.slice(2);
const hooks = JSON.parse(fs.readFileSync(plugin + '/hooks/hooks.json')).hooks;
const run = (event) => Promise.all(hooks[event].flatMap((g) => g.hooks).map((hook) =>
  new Promise((done) => {
    const child = spawn(shell, ['-c', hook.command]), out = {stdout: '', stderr: ''};
    for (const s of ['stdout', 'stderr']) child[s].setEncoding('utf8').on('data', (d) => out[s] += d);
    child.on('close', (code) => {
      console.log(JSON.stringify({event, action: /action=(\w+)/.exec(hook.command)[1], code, ...out}));
      done();
    });
    child.stdin.end(JSON.stringify({session_id: session, cwd: process.cwd()}) + '\n');
  })));
require('readline').createInterface({input: process.stdin}).on('line', async (event) => {
  await run(event);
  if (event === 'SessionEnd') process.exit();
});
"""


@unittest.skipUnless(
    shutil.which("node") and shutil.which("uv") and posix_shell("sh") is not None,
    "node, uv and, on Windows, Git Bash are required",
)
class ClaudeHookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=SOCKET_TMP)
        self.addCleanup(cleanup_temporary, temp)
        self.temp = Path(temp.name)
        self.root = self.temp / "r"
        self.data = self.temp / "data"
        self.data.mkdir()
        (self.data / "python").write_text(f"{sys._base_executable}\n", encoding="utf-8")
        self.script = self.temp / "node_modules/@anthropic-ai/claude-code/cli.js"
        self.script.parent.mkdir(parents=True)
        self.script.write_text(CLI, encoding="utf-8")

    def cli(self, session, *args):
        shell = (posix_shell("sh") or ["/bin/sh"])[0]
        process = subprocess.Popen(
            [shutil.which("node"), str(self.script), shell, session, str(PLUGIN), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf-8",
            cwd=self.temp,
            env={
                **os.environ,
                "ACDC_RELAY_DIR": str(self.root),
                "CLAUDE_PLUGIN_ROOT": PLUGIN.as_posix(),
                "CLAUDE_PLUGIN_DATA": self.data.as_posix(),
                # Inherited by a claude -p that a desktop session's agent runs.
                "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
            },
        )
        process.results = queue.Queue()

        def read():
            for line in process.stdout:
                process.results.put(json.loads(line))

        reader = threading.Thread(target=read)
        reader.start()

        def close():
            self.fire(process, "SessionEnd")
            try:
                process.wait(20)
            finally:
                process.kill()
                process.stdin.close()
                reader.join(20)
                process.stdout.close()

        self.addCleanup(close)
        return process

    def fire(self, cli, event):
        cli.stdin.write(event + "\n")
        cli.stdin.flush()

    def result(self, cli, action, timeout=15):
        """The next finished hook command, which must be this action's."""
        result = cli.results.get(timeout=timeout)
        self.assertEqual(result["action"], action, result)
        return result

    def request(self, cli, data):
        record = lifecycle.read_record(lifecycle.current_path(self.root, "claude", cli.pid))
        return asyncio.run(Relay(self.root).request(record["id"], data))

    def test_each_delivery_is_followed_by_a_new_watch_on_the_next_tool_completion(self):
        sessions = [self.cli(A, "--input-format", "stream-json"), self.cli(B)]
        for cli in sessions:
            self.fire(cli, "SessionStart")
            self.assertEqual(self.result(cli, "start")["code"], 0)
        a, b = sessions
        self.request(a, {"op": "connect", "to": self.request(b, {"op": "describe"})["id"]})
        for sender, receiver, text, watcher in (
            (a, b, "question", "watch"),
            (b, a, "answer", "watch"),
            (a, b, "follow-up", "rearm"),  # Taken by the watch that PostToolUse started.
        ):
            self.request(sender, {"op": "send", "to": None, "text": text})
            delivery = self.result(receiver, watcher)
            self.assertEqual(delivery["code"], 2)
            self.assertIn(text, delivery["stderr"])
            self.fire(receiver, "PostToolUse")
            # The new watch takes the marker and then waits, so later events do nothing.
            for _ in range(200):
                if not list(self.data.glob(f"rearm-{receiver.pid}")):
                    break
                time.sleep(0.05)
            with self.assertRaises(queue.Empty):
                receiver.results.get(timeout=1)
            self.fire(receiver, "PostToolUse")
            self.assertEqual(self.result(receiver, "rearm")["code"], 0)

    def test_a_one_prompt_cli_is_not_held_by_its_watcher(self):
        # claude -p awaits every SessionStart hook, asyncRewake ones too, before its prompt.
        lifecycle.ensure_root(self.root)
        cli = self.cli(A, "-p", "hello")
        self.fire(cli, "SessionStart")
        for result in (cli.results.get(timeout=15), cli.results.get(timeout=15)):
            self.assertEqual((result["code"], result["stdout"]), (0, ""), result)
        self.assertEqual(self.request(cli, {"op": "describe"})["thread_id"], A)

    def test_a_shared_directory_is_reported_once_and_left_as_it_is(self):
        share_directory(self.root)
        before = self.access()
        cli = self.cli(A)
        results = []
        for event in ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"):
            (self.data / f"rearm-{cli.pid}").touch()
            self.fire(cli, event)
            for _ in range(2 if event == "SessionStart" else 1):
                results.append(cli.results.get(timeout=15))
        self.assertEqual({r["code"] for r in results}, {0}, results)
        [notice] = [r for r in results if r["stdout"]]
        self.assertEqual(notice["action"], "start")
        message = json.loads(notice["stdout"])["systemMessage"]
        self.assertIn(str(self.root), message)
        self.assertIn("ACDC_RELAY_DIR", message)
        self.assertEqual(self.access(), before)
        self.assertEqual(list(self.root.iterdir()), [])

    def access(self):
        if WINDOWS:
            return subprocess.run(["icacls", str(self.root)], capture_output=True).stdout
        return self.root.stat().st_mode


class OnePromptTests(unittest.TestCase):
    def test_only_a_cli_that_runs_one_prompt_waits_for_its_hooks(self):
        for entrypoint, args, expected in [
            ("cli", "claude", False),
            ("cli", "claude explain mkdir -p x", False),
            ("sdk-cli", "claude hello", True),  # Only its output is piped.
            ("claude-desktop", "claude -p hello", True),
            ("claude-desktop", "claude\0--print\0hello\0", True),
            ("claude-desktop", "claude --input-format stream-json", False),
            ("sdk-cli", "claude -p --input-format=stream-json", False),
            ("sdk-ts", "claude --output-format stream-json --input-format stream-json", False),
            ("sdk-cli", "claude -p --input-format text --output-format stream-json", True),
        ]:
            with (
                self.subTest(entrypoint=entrypoint, args=args),
                mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": entrypoint}),
                mock.patch.object(lifecycle, "command_line", return_value=args),
            ):
                self.assertEqual(lifecycle.waits_for_hooks(1234), expected)


if __name__ == "__main__":
    unittest.main()
