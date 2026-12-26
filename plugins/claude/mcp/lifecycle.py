"""Private runtime registry, process liveness and helper replacement."""

import asyncio
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from platform_compat import (
    command_line,
    default_runtime_dir,
    parent_and_name,
    process_alive as alive,
    remove_file,
    replace_file,
    spawn_detached,
    try_lock,
    unlock,
)
from relay import Relay, ensure_root
from version import RUNTIME_ID


@lru_cache(maxsize=256)
def project_key(cwd):
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                cwd,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            # The MCP server's stdin is the protocol pipe. On Windows a child
            # inheriting it blocks while the server has a read pending on it.
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if result.returncode == 0:
            return str(Path(result.stdout.strip()).resolve())
    except (OSError, subprocess.SubprocessError):
        pass
    return str(Path(cwd).resolve())


def current_cwd():
    """A cache update can remove a long-lived MCP process's launch directory."""
    try:
        return os.getcwd()
    except FileNotFoundError:
        return str(Path.home())


def relay_root():
    return Path(os.environ.get("ACDC_RELAY_DIR", str(default_runtime_dir())))


# npm runs Claude Code as node with this package's entry script; on Windows the
# image name stays "node" whatever process.title says.
ENTRY_PACKAGES = {"claude": "/@anthropic-ai/claude-code/", "codex": "/@openai/codex/"}


def is_agent_process(pid, name, agent):
    """The CLI itself, rather than a shell, uv or interpreter between it and us."""
    if name in (agent, "claude-code"):
        return True
    # Codex releases also ship platform-suffixed binaries (codex-x86_64-pc-windows-msvc).
    if agent == "codex" and name.startswith("codex-"):
        return True
    if name in ("node", "bun"):
        return ENTRY_PACKAGES[agent] in command_line(pid).replace("\\", "/")
    return False


def owner_pid(agent):
    """Find the actual CLI ancestor rather than an intermediate hook shell/uv."""
    pid = os.getppid()
    for _ in range(12):
        found = parent_and_name(pid)
        if found is None:
            break
        parent, name = found
        if is_agent_process(pid, name, agent):
            return pid
        pid = parent
        if pid <= 1:
            break
    return None


def waits_for_hooks(owner):
    """True for a Claude CLI that runs one prompt and exits (claude -p "...").

    It runs asyncRewake hooks in the foreground, as there is no later turn to wake, so
    a watcher would hold the prompt until it expires. With streaming input it does not.
    """
    args = command_line(owner).replace("\0", " ").replace("=", " ").split()
    if ("--input-format", "stream-json") in zip(args, args[1:]):
        return False
    # The CLI names itself cli or sdk-cli (also when only its output is piped), unless
    # it inherited the name of a host that started it, such as claude-desktop.
    entrypoint = os.environ.get("CLAUDE_CODE_ENTRYPOINT")
    if entrypoint in ("cli", "sdk-cli"):
        return entrypoint == "sdk-cli"
    return "-p" in args or "--print" in args


def record_path(root, agent, session_id, owner):
    return Path(root) / f"{agent}-{session_id}-{owner}.json"


def current_path(root, agent, owner):
    return Path(root) / f"current-{agent}-{owner}.json"


def read_record(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_record(path, value):
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value))
    temporary.chmod(0o600)
    replace_file(temporary, path)


def plugin_data(name):
    """A file that hooks/run.sh reads before starting Python; None outside Claude Code plugins."""
    root = os.environ.get("CLAUDE_PLUGIN_DATA")
    return Path(root) / name if root else None


def record_interpreter():
    """Let hooks run this interpreter instead of whatever python3 is on PATH.

    The base interpreter outlives uv's cached environment, and hooks need only the
    standard library. A Windows app execution alias is left out; see hooks/run.sh.
    """
    path = plugin_data("python")
    interpreter = getattr(sys, "_base_executable", None) or sys.executable
    if path is None or "windowsapps" in interpreter.lower():
        return
    with suppress(OSError):  # Hooks then search PATH.
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(interpreter + "\n", encoding="utf-8", newline="\n")
        replace_file(temporary, path)


def request_rearm(owner):
    """After a delivery, have this CLI's next tool completion or turn end watch again."""
    path = plugin_data(f"rearm-{owner}")
    if path:
        with suppress(OSError):  # The next prompt watches again without it.
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()


def take_rearm(owner):
    """Remove this CLI's marker, and those of exited CLIs, before trying to watch.

    Removing it first means a watch that fails is retried at the next prompt rather
    than at every tool completion.
    """
    pattern = plugin_data("rearm-*")
    for path in pattern.parent.glob(pattern.name) if pattern else ():
        marked = path.name.removeprefix("rearm-")
        if marked == str(owner) or not (marked.isdigit() and alive(int(marked))):
            remove_file(path)


@asynccontextmanager
async def exclusive_lock(path):
    # Nonblocking acquisition keeps two tasks in one event loop from deadlocking.
    with path.open("a") as lock:
        while not try_lock(lock):
            await asyncio.sleep(0.02)
        try:
            yield
        finally:
            unlock(lock)


def _is_discovery_process(pid, owner):
    """A stale marker's PID may now be someone else's; never signal that process."""
    args = command_line(pid)
    return "session.py" in args and "discover" in args and f'"owner_pid": {owner}' in args


def discovery_stop_path(root, owner):
    return Path(root) / f"codex-{owner}.discovery.stop"


async def stop_discovery(root, owner, pid):
    """Ask the helper to stop so it retires its brokers, then force it if it does not.

    Forcing is SIGTERM, which the helper handles on POSIX; on Windows it is
    TerminateProcess, which skips cleanup. Brokers then exit within a second
    because they watch their controller's PID.
    """
    request = discovery_stop_path(root, owner)
    request.touch()
    try:
        for attempt in range(160):
            if not alive(pid):
                return True
            if attempt == 60:  # Helpers older than the stop request ignore it.
                os.kill(pid, signal.SIGTERM)
            await asyncio.sleep(0.05)
        return False
    finally:
        request.unlink(missing_ok=True)


async def ensure_discovery(owner, script):
    """Run one discovery helper per Codex CLI, replacing it after a plugin update."""
    if owner is None:
        return
    root = relay_root()
    ensure_root(root)
    marker = root / f"codex-{owner}.discovery.json"
    async with exclusive_lock(root / f"codex-{owner}.discovery-start.lock"):
        status = read_record(marker) or {}
        pid = status.get("pid")
        if alive(pid) and _is_discovery_process(pid, owner):
            if status.get("runtime_id") == RUNTIME_ID:
                return
            # Brokers exit with their helper, so wait until no session is in a room.
            for peer in await Relay(root).peers():
                if peer.get("owner_pid") == owner and peer.get("room"):
                    return
            if not await stop_discovery(root, owner, pid):
                return
        child = spawn_detached(
            [
                sys.executable,
                str(script),
                "discover",
                "--agent",
                "codex",
                "--data",
                json.dumps({"owner_pid": owner}),
            ],
            cwd=root,
        )
        # The helper also records its own PID once it holds the lock: a venv
        # interpreter on Windows is a launcher whose PID differs from the helper's.
        if (read_record(marker) or {}).get("pid") in (None, pid):
            write_record(marker, {"pid": child.pid, "runtime_id": RUNTIME_ID})
