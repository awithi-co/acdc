"""The operating-system layer behaves the same on Linux, macOS and Windows."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

from process_support import SOCKET_TMP, WINDOWS

MCP = Path(__file__).parents[1] / "plugins/claude/mcp"
spec = importlib.util.spec_from_file_location("platform_compat", MCP / "platform_compat.py")
compat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compat)


class RuntimeDirectoryTests(unittest.TestCase):
    def test_default_socket_paths_fit_the_af_unix_limit(self):
        # macOS allows 104 bytes including the terminator; Linux and Windows 108.
        path = compat.default_runtime_dir() / f"claude-{uuid.uuid4()}.sock"
        self.assertLess(len(os.fsencode(path)), 104, path)

    @unittest.skipUnless(sys.platform == "win32", "AppData is virtualized only on Windows")
    def test_windows_runtime_directory_is_outside_virtualized_app_data(self):
        # Packaged apps (Claude, Codex Desktop) see private copies of AppData.
        runtime = compat.default_runtime_dir().resolve()
        for variable in ("LOCALAPPDATA", "APPDATA"):
            base = Path(os.environ[variable]).resolve()
            self.assertFalse(runtime.is_relative_to(base), (runtime, base))

    def test_private_directory_is_recognized_and_links_are_not(self):
        with tempfile.TemporaryDirectory() as temp:
            private = Path(temp) / "private"
            compat.make_private_dir(private)
            self.assertTrue(compat.is_private_dir(private))
            link = Path(temp) / "link"
            try:
                link.symlink_to(private, target_is_directory=True)
            except OSError:
                if not WINDOWS:
                    raise
                # Unprivileged Windows users cannot make symlinks, but can make junctions.
                subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(private)],
                    check=True,
                    capture_output=True,
                )
            self.assertFalse(compat.is_private_dir(link))

    @unittest.skipUnless(WINDOWS, "Windows ACLs")
    def test_directory_shared_with_other_users_is_not_private(self):
        with tempfile.TemporaryDirectory() as temp:
            shared = Path(temp) / "shared"
            shared.mkdir()
            # BUILTIN\Users may modify it and everything created inside.
            subprocess.run(
                ["icacls", str(shared), "/grant", "*S-1-5-32-545:(OI)(CI)M"],
                check=True,
                capture_output=True,
            )
            self.assertFalse(compat.is_private_dir(shared))
            compat.make_private_dir(shared)  # An existing directory is left alone.
            self.assertFalse(compat.is_private_dir(shared))
            # A new directory drops what it would inherit from a shared parent.
            private = shared / "relay"
            compat.make_private_dir(private)
            self.assertTrue(compat.is_private_dir(private))

    @unittest.skipUnless(WINDOWS, "Codex's sandbox accounts exist only on Windows")
    def test_access_granted_on_the_profile_entries_does_not_reach_the_runtime_directory(self):
        # As Codex's sandbox setup does to each entry of the profile on every launch.
        def grant(entry):
            subprocess.run(
                ["icacls", str(entry), "/grant", "*S-1-5-32-545:(OI)(CI)(RX)"],
                check=True,
                capture_output=True,
            )

        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
            compat.Path, "home", return_value=Path(temp)
        ):
            runtime = compat.default_runtime_dir()
            entry = Path(temp) / runtime.relative_to(temp).parts[0]
            entry.mkdir()
            grant(entry)  # Left by an earlier version's directory.
            compat.make_private_dir(runtime)
            self.assertTrue(compat.is_private_dir(runtime))
            (runtime / "room.jsonl").touch()
            grant(entry)
            self.assertFalse(compat.is_private_dir(entry))
            self.assertTrue(compat.is_private_dir(runtime))
            self.assertTrue(compat.is_private_dir(runtime / "room.jsonl"))

    def test_concurrent_creators_never_see_an_open_directory(self):
        # SessionStart runs two hooks at once.
        with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(8) as pool:
            def create(path):
                compat.make_private_dir(path)
                return compat.is_private_dir(path)

            paths = [Path(temp) / str(n) for n in range(25) for _ in range(8)]
            self.assertTrue(all(pool.map(create, paths)))

    @unittest.skipIf(WINDOWS, "Windows privacy comes from ACLs, not mode bits")
    def test_group_readable_directory_is_not_private(self):
        with tempfile.TemporaryDirectory() as temp:
            shared = Path(temp) / "shared"
            shared.mkdir(mode=0o755)
            shared.chmod(0o755)
            self.assertFalse(compat.is_private_dir(shared))

    def test_replace_and_remove_tolerate_a_concurrent_reader(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "record.json"
            target.write_text("old")
            source = Path(temp) / "record.tmp"
            source.write_text("new")
            reader = target.open()
            threading.Timer(0.05, reader.close).start()
            compat.replace_file(source, target)
            self.assertEqual(target.read_text(), "new")
            reader = target.open()
            threading.Timer(0.05, reader.close).start()
            compat.remove_file(target)
            self.assertFalse(target.exists())
            compat.remove_file(target)  # Already gone is not an error.


class LockTests(unittest.TestCase):
    def test_lock_excludes_other_holders_until_released(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.lock"
            with path.open("a") as first, path.open("a") as second:
                self.assertTrue(compat.try_lock(first))
                self.assertFalse(compat.try_lock(second))
                compat.unlock(first)
                self.assertTrue(compat.try_lock(second))
                compat.unlock(second)

    def test_lock_is_released_when_the_holder_exits(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.lock"
            code = (
                "import importlib.util,sys,time\n"
                "s=importlib.util.spec_from_file_location('c',sys.argv[1])\n"
                "c=importlib.util.module_from_spec(s);s.loader.exec_module(c)\n"
                "f=open(sys.argv[2],'a');assert c.try_lock(f);print('held',flush=True)\n"
                "time.sleep(30)\n"
            )
            holder = subprocess.Popen(
                [sys.executable, "-c", code, str(MCP / "platform_compat.py"), str(path)],
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertEqual(holder.stdout.readline().strip(), "held")
                with path.open("a") as lock:
                    self.assertFalse(compat.try_lock(lock))
                    holder.kill()
                    holder.wait()
                    for _ in range(100):
                        if compat.try_lock(lock):
                            break
                        time.sleep(0.02)
                    else:
                        self.fail("lock outlived its holder")
                    compat.unlock(lock)
            finally:
                holder.kill()
                holder.wait()
                holder.stdout.close()


class ProcessTests(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "Win32 OpenProcess")
    def test_process_this_user_cannot_open_is_not_alive(self):
        # As kill(pid, 0) raising PermissionError on POSIX: such a PID was reused.
        def denied(*_):
            ctypes.set_last_error(5)  # ERROR_ACCESS_DENIED
            return None

        import ctypes
        from unittest.mock import patch

        with patch.object(compat._kernel32, "OpenProcess", denied):
            self.assertFalse(compat.process_alive(os.getpid()))

    def test_liveness(self):
        self.assertTrue(compat.process_alive(os.getpid()))
        for pid in (None, 0, -1, True, "1", 2**31 - 2):
            with self.subTest(pid=pid):
                self.assertFalse(compat.process_alive(pid))
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()  # Still unreaped on POSIX until Popen is collected.
        for _ in range(200):
            if not compat.process_alive(child.pid):
                break
            time.sleep(0.01)
        self.assertFalse(compat.process_alive(child.pid))

    def test_parent_and_name_walk_toward_the_cli(self):
        parent, name = compat.parent_and_name(os.getpid())
        self.assertEqual(parent, os.getppid())
        self.assertIn("python", name.lower())
        self.assertFalse(name.lower().endswith(".exe"))
        self.assertNotIn(os.sep, name)
        self.assertIsNone(compat.parent_and_name(None))

    def test_command_line_is_unquoted(self):
        data = json.dumps({"owner_pid": 4242})
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", "discover", data]
        )
        try:
            for _ in range(100):
                args = compat.command_line(child.pid)
                if data in args:
                    break
                time.sleep(0.02)
            self.assertIn("discover", args)
            self.assertIn('"owner_pid": 4242', args)
        finally:
            child.kill()
            child.wait()
        self.assertEqual(compat.command_line(None), "")

    def test_detached_helper_runs_in_its_directory_outside_the_caller_group(self):
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / "report.json"
            code = (
                "import json,os,sys\n"
                "group=os.getsid(0) if hasattr(os,'getsid') else None\n"
                "open(sys.argv[1],'w').write(json.dumps([os.getcwd(),group]))\n"
            )
            child = compat.spawn_detached([sys.executable, "-c", code, str(report)], cwd=temp)
            self.assertEqual(child.wait(timeout=10), 0)
            cwd, group = json.loads(report.read_text())
            self.assertEqual(Path(cwd).resolve(), Path(temp).resolve())
            if group is not None:
                self.assertNotEqual(group, os.getsid(0))

    @unittest.skipUnless(WINDOWS, "npm installs .cmd shims only on Windows")
    def test_npm_shims_run_their_node_entry_point(self):
        with tempfile.TemporaryDirectory() as temp:
            bindir = Path(temp)
            entry = bindir / "node_modules/@openai/codex/bin/codex.js"
            entry.parent.mkdir(parents=True)
            entry.write_text("")
            shim = bindir / "fakecli.cmd"
            shim.write_text('@ECHO off\r\n"node"  "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
            (bindir / "plain.cmd").write_text("@echo %*\r\n")
            path = os.environ["PATH"]
            os.environ["PATH"] = f"{bindir}{os.pathsep}{path}"
            try:
                argv = compat.command("fakecli")
                self.assertEqual(Path(argv[-1]), entry)
                self.assertTrue(Path(argv[0]).stem.lower() == "node")
                with self.assertRaises(FileNotFoundError):
                    compat.command("plain")
            finally:
                os.environ["PATH"] = path

    @unittest.skipIf(WINDOWS, "POSIX runs installed CLIs by name")
    def test_posix_runs_clis_by_name(self):
        self.assertEqual(compat.command("codex"), ["codex"])


class SignalTests(unittest.IsolatedAsyncioTestCase):
    async def test_termination_request_reaches_the_event_loop(self):
        stopped = asyncio.Event()
        previous = signal.getsignal(signal.SIGTERM)
        compat.on_termination(stopped.set)
        try:
            signal.raise_signal(signal.SIGTERM)
            await asyncio.wait_for(stopped.wait(), 2)
        finally:
            loop = asyncio.get_running_loop()
            try:
                loop.remove_signal_handler(signal.SIGTERM)
            except NotImplementedError:
                signal.signal(signal.SIGTERM, previous)


class UnixSocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SOCKET_TMP)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "peer.sock"

    async def echo(self, reader, writer):
        line = await reader.readline()
        writer.write(b"echo " + line)
        await writer.drain()
        writer.close()

    async def request(self, text):
        reader, writer = await compat.open_unix_connection(self.path, limit=65536)
        writer.write(text.encode() + b"\n")
        await writer.drain()
        try:
            return (await reader.readline()).decode()
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_concurrent_requests_round_trip_large_utf8_lines(self):
        server = await compat.start_unix_server(self.echo, self.path, 65536)
        try:
            texts = [f"{i} " + "가😀" * 4000 for i in range(20)]
            replies = await asyncio.gather(*map(self.request, texts))
            self.assertEqual(replies, [f"echo {t}\n" for t in texts])
        finally:
            server.close()
            await server.wait_closed()

    async def test_closed_server_refuses_and_stale_socket_file_is_unreachable(self):
        server = await compat.start_unix_server(self.echo, self.path, 65536)
        server.close()
        await server.wait_closed()
        with self.assertRaises(OSError):
            await self.request("late")
        compat.remove_file(self.path)
        with self.assertRaises(OSError):
            await self.request("gone")

    async def test_close_does_not_wait_for_idle_clients(self):
        connected = asyncio.Event()
        handlers = set()

        async def idle(reader, writer):
            handlers.add(asyncio.current_task())
            connected.set()
            await reader.read()

        server = await compat.start_unix_server(idle, self.path, 65536)
        _, writer = await compat.open_unix_connection(self.path, limit=65536)
        await asyncio.wait_for(connected.wait(), 2)
        started = time.monotonic()
        server.close()
        for task in handlers:
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)
        await asyncio.wait_for(server.wait_closed(), 2)
        self.assertLess(time.monotonic() - started, 1)
        writer.close()

    async def test_socket_path_with_non_ascii_directory(self):
        # Winsock reads sun_path as UTF-8; the ANSI code page cannot spell all of these.
        directory = Path(self.temp.name) / "테스트 😀"
        directory.mkdir()
        self.path = directory / "peer.sock"
        server = await compat.start_unix_server(self.echo, self.path, 65536)
        try:
            self.assertEqual([p.name for p in directory.iterdir()], ["peer.sock"])
            self.assertEqual(await self.request("한글"), "echo 한글\n")
        finally:
            server.close()
            await server.wait_closed()

    @unittest.skipUnless(WINDOWS, "the accept thread is the Windows server")
    async def test_failed_accept_does_not_stop_the_server(self):
        from unittest.mock import patch

        real = compat._accept_handle
        failures = []

        def flaky(listener):
            if not failures:
                failures.append(10054)  # WSAECONNRESET: the client left before accept.
                return None, 10054
            return real(listener)

        with patch.object(compat, "_accept_handle", flaky):
            server = await compat.start_unix_server(self.echo, self.path, 65536)
            try:
                # After the simulated failure the server keeps accepting and serving.
                _, first = await compat.open_unix_connection(self.path, limit=65536)
                self.assertEqual(await asyncio.wait_for(self.request("next"), 5), "echo next\n")
                first.close()
            finally:
                server.close()
                await server.wait_closed()
        self.assertEqual(failures, [10054])

    async def test_blocking_socket_for_other_libraries(self):
        server = await compat.start_unix_server(self.echo, self.path, 65536)
        try:
            sock = await asyncio.to_thread(compat.connect_unix_socket, self.path)
            with sock:
                await asyncio.to_thread(sock.sendall, b"hi\n")
                self.assertEqual(await asyncio.to_thread(sock.recv, 100), b"echo hi\n")
        finally:
            server.close()
            await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
