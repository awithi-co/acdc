"""Process inspection that works with or without /proc (Linux and macOS), and test
helpers for the platforms the runtime supports."""

from pathlib import Path
import shutil
import subprocess
import sys
import time

WINDOWS = sys.platform == "win32"
# macOS caps Unix socket paths at 104 bytes; its default TMPDIR is too long.
SOCKET_TMP = "/tmp" if sys.platform == "darwin" else None


def share_directory(path):
    """Create the directory and let other accounts read it."""
    path.mkdir()
    if WINDOWS:
        subprocess.run(
            ["icacls", str(path), "/grant", "*S-1-5-32-545:(OI)(CI)(RX)"],
            check=True,
            capture_output=True,
        )
    else:
        path.chmod(0o755)


def cleanup_temporary(temp):
    """Remove a TemporaryDirectory once helpers using it as their working
    directory have exited; Windows refuses to remove it before then."""
    for _ in range(100):
        try:
            temp.cleanup()
            return
        except PermissionError:
            time.sleep(0.05)
    temp.cleanup()


def posix_shell(name):
    """argv prefix for a POSIX shell script: directly on POSIX, Git Bash's on Windows.

    Windows also ships a WSL bash.exe in System32, which runs a different machine.
    """
    if not WINDOWS:
        return []
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        if (parent / "git-bash.exe").is_file():
            return [str(parent / "bin" / f"{name}.exe")]
    return None


def process_state(pid):
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        return stat.read_text().rsplit(")", 1)[1].split()[0]
    result = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    )
    return result.stdout.strip()[:1]


def process_cwd(pid):
    if Path("/proc").is_dir():
        return Path(f"/proc/{pid}/cwd").resolve()
    result = subprocess.run(
        ["lsof", "-a", "-d", "cwd", "-p", str(pid), "-Fn"],
        capture_output=True,
        text=True,
        check=True,
    )
    name = next(line[1:] for line in result.stdout.splitlines() if line.startswith("n"))
    return Path(name).resolve()
