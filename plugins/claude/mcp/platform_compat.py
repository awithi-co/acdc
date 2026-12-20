"""Operating-system primitives for the runtime; no other module branches on the platform.

POSIX uses fcntl locks, /proc or ps, signals and asyncio's Unix sockets. Windows
uses msvcrt locks and Win32 process queries, and reaches AF_UNIX sockets through
Winsock directly because CPython does not expose that family there. Both sides
keep one transport: a same-user Unix socket file in a private directory.
"""

import asyncio
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

WINDOWS = sys.platform == "win32"

if WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt
else:
    import fcntl


# Runtime directory


def default_runtime_dir():
    """A per-user directory whose socket paths fit the AF_UNIX limit (104 bytes on macOS)."""
    if WINDOWS:
        # Not under AppData: packaged apps such as Claude and Codex Desktop each get a
        # private copy of it, so their sessions would never meet. The profile is shared
        # and far shorter than TEMP.
        return Path.home() / ".acdc-relay"
    # macOS's per-user TMPDIR alone is ~50 bytes, and a fixed /tmp also keeps
    # processes launched without TMPDIR in the same place.
    base = "/tmp" if sys.platform == "darwin" else tempfile.gettempdir()
    return Path(base) / f"acdc-relay-{os.getuid()}"


def make_private_dir(path):
    """Create the directory, with access for this user only if it is new."""
    path = Path(path)
    if not WINDOWS:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return
    try:
        path.mkdir(parents=True)
    except FileExistsError:
        return
    # mkdir's mode is ignored on Windows; replace the inherited ACL instead.
    _win_restrict_to_owner(path)


def is_private_dir(path):
    """True when only this user can reach the directory and it is not a link."""
    info = os.lstat(path)
    if WINDOWS:
        # Symlinks and junctions are both reparse points. st_uid/st_mode do not
        # model Windows ownership, so read the owner and ACL instead.
        if info.st_file_attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
            return False
        return _win_owner_only(path)
    return (
        not Path(path).is_symlink()
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
    )


def _retry_sharing_violation(operation, *args):
    """Windows refuses to replace or delete a file another process has open;
    readers here hold files for microseconds, so retry briefly."""
    for _ in range(50):
        try:
            return operation(*args)
        except PermissionError:
            if not WINDOWS:
                raise
            time.sleep(0.01)
    return operation(*args)


def replace_file(source, target):
    _retry_sharing_violation(os.replace, source, target)


def remove_file(path):
    try:
        _retry_sharing_violation(os.unlink, path)
    except FileNotFoundError:
        pass


# File locks


def try_lock(file):
    """Take an exclusive lock on an open file without waiting; False if held elsewhere."""
    if WINDOWS:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def unlock(file):
    if WINDOWS:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file, fcntl.LOCK_UN)


# Processes


def _ps(pid, field):
    """Read one process field where /proc is unavailable (macOS)."""
    result = subprocess.run(
        ["ps", "-o", f"{field}=", "-p", str(pid)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=2,
    )
    return result.stdout.strip()


def _load_libproc():
    """macOS process introspection without spawning ps on every poll."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        library.proc_pidinfo.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int
        ]
        library.proc_pidfdinfo.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int
        ]
        return ctypes, library
    except (OSError, AttributeError):
        return None


_LIBPROC = _load_libproc()
# <sys/proc_info.h>: PROC_PIDLISTFDS, PROC_PIDTBSDINFO, PROC_PIDFDVNODEPATHINFO.
_LIST_FDS, _BSD_INFO, _VNODE_PATH = 1, 3, 2
_BSD_INFO_SIZE, _VNODE_PATH_SIZE, _VNODE_PATH_OFFSET = 136, 1200, 176
_FD_TYPE_VNODE, _ZOMBIE = 1, 5


def _darwin_running(pid):
    ctypes, library = _LIBPROC
    buffer = ctypes.create_string_buffer(_BSD_INFO_SIZE)
    # A zombie has no task left, so the call fails for it as for an exited PID.
    if library.proc_pidinfo(pid, _BSD_INFO, 0, buffer, _BSD_INFO_SIZE) != _BSD_INFO_SIZE:
        return False
    return int.from_bytes(buffer.raw[4:8], sys.byteorder) != _ZOMBIE


def _darwin_open_files(pid):
    ctypes, library = _LIBPROC
    size = library.proc_pidinfo(pid, _LIST_FDS, 0, None, 0)
    if size <= 0:
        return None
    buffer = ctypes.create_string_buffer(size + 64 * 8)  # Room for fds opened meanwhile.
    size = library.proc_pidinfo(pid, _LIST_FDS, 0, buffer, len(buffer))
    if size <= 0:
        return None
    paths = []
    for offset in range(0, size - size % 8, 8):
        fd = int.from_bytes(buffer.raw[offset:offset + 4], sys.byteorder, signed=True)
        kind = int.from_bytes(buffer.raw[offset + 4:offset + 8], sys.byteorder)
        if kind != _FD_TYPE_VNODE:
            continue
        info = ctypes.create_string_buffer(_VNODE_PATH_SIZE)
        if library.proc_pidfdinfo(pid, fd, _VNODE_PATH, info, _VNODE_PATH_SIZE) == _VNODE_PATH_SIZE:
            path = info.raw[_VNODE_PATH_OFFSET:].split(b"\0", 1)[0]
            paths.append(os.fsdecode(path))
    return paths


def open_files(pid):
    """Paths of files a process holds open, or None where they cannot be read.

    Linux reads /proc and macOS libproc; neither spawns a process. Windows has no
    such query without a driver-level handle walk, so it reports None.
    """
    if not _valid_pid(pid):
        return None
    fds = Path(f"/proc/{pid}/fd")
    if fds.parent.parent.is_dir():
        try:
            entries = list(fds.iterdir())
        except OSError:
            return None
        paths = []
        for entry in entries:
            try:
                paths.append(os.readlink(entry))
            except OSError:
                pass  # Closed while listing.
        return paths
    if _LIBPROC is not None:
        return _darwin_open_files(pid)
    return None


def _valid_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def process_alive(pid):
    """True while the process runs; exited and zombie processes are not alive."""
    if not _valid_pid(pid):
        return False
    if WINDOWS:
        return _win_alive(pid)
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat")
        if stat.parent.parent.is_dir():
            state = stat.read_text().rsplit(")", 1)[1].split()[0]
        elif _LIBPROC is not None:
            return _darwin_running(pid)
        else:
            state = _ps(pid, "stat")[:1]
        return state not in ("", "Z", "X")
    except (OSError, IndexError, subprocess.SubprocessError):
        return False


def parent_and_name(pid):
    """(parent PID, executable name without directory or .exe), or None."""
    if not _valid_pid(pid):
        return None
    if WINDOWS:
        return _win_parent_and_name(pid)
    try:
        result = subprocess.run(
            ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        parent, command = result.stdout.strip().split(None, 1)
        return int(parent), Path(command).name
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def command_line(pid):
    """The process's arguments, unquoted and separated by whitespace or NUL; "" if unknown."""
    if not _valid_pid(pid):
        return ""
    if WINDOWS:
        return _win_command_line(pid)
    cmdline = Path(f"/proc/{pid}/cmdline")
    try:
        if cmdline.parent.parent.is_dir():
            return cmdline.read_bytes().decode(errors="replace")
        return _ps(pid, "command")
    except (OSError, subprocess.SubprocessError):
        return ""


def spawn_detached(argv, cwd):
    """Start a helper that outlives the hook or server that launched it."""
    options = dict(
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
    )
    if not WINDOWS:
        return subprocess.Popen(argv, start_new_session=True, **options)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    try:
        # Leave the launcher's job object so its cleanup does not end the helper.
        return subprocess.Popen(
            argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options
        )
    except PermissionError:
        # The job forbids breakaway; the helper still ends with its owner CLI.
        return subprocess.Popen(argv, creationflags=flags, **options)


def command(name):
    """argv prefix that runs an installed CLI without a shell.

    npm installs Windows CLIs as .cmd shims, and running a .cmd would pass
    message text through cmd.exe parsing. Run the shim's Node entry point instead.
    """
    if not WINDOWS:
        return [name]
    found = shutil.which(name)
    if found is None:
        return [name]
    path = Path(found)
    if path.suffix.lower() not in (".cmd", ".bat"):
        return [str(path)]
    target = _npm_shim_target(path)
    if target is None:
        raise FileNotFoundError(f"{path} is a batch file; install the {name} executable")
    node = path.with_name("node.exe")
    return [str(node) if node.is_file() else (shutil.which("node") or "node"), str(target)]


def _npm_shim_target(shim):
    text = shim.read_text(errors="replace")
    marker = '"%dp0%\\'
    start = text.rfind(marker)
    if start < 0:
        return None
    relative = text[start + len(marker) :].split('"', 1)[0]
    target = shim.parent / relative
    return target if target.suffix == ".js" and target.is_file() else None


# Signals


def on_termination(callback, signals=(signal.SIGTERM,)):
    """Run callback in the event loop when the process is asked to stop.

    Windows event loops lack add_signal_handler. There another process cannot
    send SIGTERM at all, so this covers console interrupts and in-process raises.
    """
    loop = asyncio.get_running_loop()
    for sig in signals:
        try:
            loop.add_signal_handler(sig, callback)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(callback))


# Unix sockets


async def start_unix_server(handler, path, limit):
    """Listen on a socket file that only this user can use; returns close()/wait_closed()."""
    if not WINDOWS:
        server = await asyncio.start_unix_server(handler, path=path, limit=limit)
        os.chmod(path, 0o600)
        return server
    server = _WinUnixServer(handler, path, limit)
    server.start()
    return server


async def open_unix_connection(path, limit):
    if not WINDOWS:
        return await asyncio.open_unix_connection(path, limit=limit)
    sock = await asyncio.to_thread(connect_unix_socket, path)
    return await asyncio.open_connection(sock=sock, limit=limit)


def connect_unix_socket(path):
    """A connected stream socket for libraries that accept sock= (e.g. websockets)."""
    if not WINDOWS:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(os.fspath(path))
        except OSError:
            sock.close()
            raise
        return sock
    return _win_unix_socket(path, "connect")


# Windows implementation details


if WINDOWS:
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)

    _SYNCHRONIZE = 0x00100000
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _WAIT_TIMEOUT = 0x102
    _TH32CS_SNAPPROCESS = 0x2
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _PROCESS_COMMAND_LINE_INFORMATION = 60
    _AF_UNIX = 1
    _INVALID_SOCKET = ctypes.c_size_t(-1).value
    _SUN_PATH_BYTES = 108

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.c_void_p),
        ]

    class _SockaddrUn(ctypes.Structure):
        _fields_ = [
            ("sun_family", ctypes.c_ushort),
            ("sun_path", ctypes.c_char * _SUN_PATH_BYTES),
        ]

    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    _shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    _shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    _ws2.socket.restype = ctypes.c_size_t
    _ws2.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _ws2.connect.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    _ws2.bind.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    _ws2.accept.restype = ctypes.c_size_t
    _ws2.accept.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    _ws2.closesocket.argtypes = [ctypes.c_size_t]

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _SE_FILE_OBJECT = 1
    _OWNER_SECURITY_INFORMATION = 0x1
    _DACL_SECURITY_INFORMATION = 0x4
    _PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
    _TOKEN_QUERY = 0x8
    _TOKEN_USER = 1
    _ACCESS_ALLOWED_ACE_TYPE = 0
    _ACCESS_DENIED_ACE_TYPE = 1
    _INHERIT_ONLY_ACE = 0x8
    # Principals that can already act as any user: LocalSystem, Administrators.
    _TRUSTED_SIDS = ("S-1-5-18", "S-1-5-32-544")
    # OWNER RIGHTS is whoever owns the object, which is checked separately.
    _OWNER_RIGHTS_SID = "S-1-3-4"

    class _AceHeader(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        ]

    class _AccessAce(ctypes.Structure):
        _fields_ = [("Header", _AceHeader), ("Mask", wintypes.DWORD), ("SidStart", wintypes.DWORD)]

    class _AclSizeInformation(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    _advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
    ]
    _advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
    ]
    _advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    _advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    def _sid_string(sid):
        text = wintypes.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            _kernel32.LocalFree(text)

    def _current_user_sid():
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(
            _kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            size = wintypes.DWORD(0)
            _advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not _advapi32.GetTokenInformation(
                token, _TOKEN_USER, buffer, size, ctypes.byref(size)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            # TOKEN_USER begins with SID_AND_ATTRIBUTES, whose first field is the SID pointer.
            return _sid_string(ctypes.c_void_p.from_buffer(buffer).value)
        finally:
            _kernel32.CloseHandle(token)

    def _win_owner_only(path):
        """Owned by this user (or an administrator), and no other principal is granted access."""
        owner = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        status = _advapi32.GetNamedSecurityInfoW(
            str(path), _SE_FILE_OBJECT,
            _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
            ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor),
        )
        if status:
            return False
        try:
            user = _current_user_sid()
            trusted = {user, *_TRUSTED_SIDS}
            if _sid_string(owner) not in trusted:
                return False
            if not dacl:  # A NULL DACL grants everyone full access.
                return False
            info = _AclSizeInformation()
            if not _advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
                return False
            for index in range(info.AceCount):
                ace = ctypes.c_void_p()
                if not _advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                    return False
                header = _AceHeader.from_address(ace.value)
                if header.AceType == _ACCESS_DENIED_ACE_TYPE or header.AceFlags & _INHERIT_ONLY_ACE:
                    continue
                if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                    return False  # Conditional or object grants: do not guess.
                entry = _AccessAce.from_address(ace.value)
                sid = _sid_string(ace.value + _AccessAce.SidStart.offset)
                if entry.Mask and sid not in trusted and sid != _OWNER_RIGHTS_SID:
                    return False
            return True
        finally:
            _kernel32.LocalFree(descriptor)

    def _win_restrict_to_owner(path):
        """Replace the inherited ACL with full access for this user, SYSTEM and Administrators."""
        sddl = f"D:P(A;OICI;FA;;;{_current_user_sid()})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            present, defaulted = wintypes.BOOL(), wintypes.BOOL()
            dacl = ctypes.c_void_p()
            if not _advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            status = _advapi32.SetNamedSecurityInfoW(
                str(path), _SE_FILE_OBJECT,
                _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, dacl, None,
            )
            if status:
                raise ctypes.WinError(status)
        finally:
            _kernel32.LocalFree(descriptor)

    def _win_alive(pid):
        handle = _kernel32.OpenProcess(_SYNCHRONIZE, False, pid)
        if not handle:
            # As on POSIX, where kill(pid, 0) raises PermissionError, a process
            # this user may not open is not one of its CLIs: the PID was reused.
            return False
        try:
            return _kernel32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
        finally:
            _kernel32.CloseHandle(handle)

    def _win_parent_and_name(pid):
        snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snapshot == _INVALID_HANDLE:
            return None
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            found = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                if entry.th32ProcessID == pid:
                    name = entry.szExeFile
                    if name.lower().endswith(".exe"):
                        name = name[:-4]
                    return entry.th32ParentProcessID, name
                found = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            return None
        finally:
            _kernel32.CloseHandle(snapshot)

    def _win_command_line(pid):
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            size = wintypes.ULONG(0)
            _ntdll.NtQueryInformationProcess(
                handle, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size)
            )
            if not size.value:
                return ""
            buffer = ctypes.create_string_buffer(size.value)
            status = _ntdll.NtQueryInformationProcess(
                handle,
                _PROCESS_COMMAND_LINE_INFORMATION,
                buffer,
                size,
                ctypes.byref(size),
            )
            if status < 0:
                return ""
            text = _UnicodeString.from_buffer(buffer)
            raw = ctypes.wstring_at(text.Buffer, text.Length // 2)
        finally:
            _kernel32.CloseHandle(handle)
        count = ctypes.c_int(0)
        argv = _shell32.CommandLineToArgvW(raw, ctypes.byref(count))
        if not argv:
            return raw
        try:
            return " ".join(argv[i] for i in range(count.value))
        finally:
            _kernel32.LocalFree(argv)

    # accept() errors after which the listener itself is unusable.
    _LISTENER_GONE = {10004, 10009, 10022, 10038}  # EINTR, EBADF, EINVAL, ENOTSOCK

    def _accept_handle(listener):
        """(handle, None), or (None, WSA error code)."""
        handle = _ws2.accept(listener.fileno(), None, None)
        if handle == _INVALID_SOCKET:
            return None, ctypes.get_last_error()
        return handle, None

    def _win_unix_socket(path, operation):
        encoded = os.fsencode(path)
        if len(encoded) >= _SUN_PATH_BYTES:
            raise OSError(f"Socket path exceeds {_SUN_PATH_BYTES - 1} bytes: {path}")
        handle = _ws2.socket(_AF_UNIX, socket.SOCK_STREAM, 0)
        if handle == _INVALID_SOCKET:
            raise ctypes.WinError(ctypes.get_last_error())
        address = _SockaddrUn(_AF_UNIX, encoded)
        call = _ws2.connect if operation == "connect" else _ws2.bind
        if call(handle, ctypes.byref(address), ctypes.sizeof(address)) != 0:
            error = ctypes.get_last_error()
            _ws2.closesocket(handle)
            raise ctypes.WinError(error)
        return _WinUnixSocket(_AF_UNIX, socket.SOCK_STREAM, 0, fileno=handle)

    class _WinUnixSocket(socket.socket):
        """CPython cannot decode AF_UNIX addresses on Windows; report them unnamed."""

        def getsockname(self):
            return ""

        def getpeername(self):
            return ""

    class _WinUnixServer:
        """asyncio.start_unix_server for Windows.

        The proactor's AcceptEx cannot return AF_UNIX addresses, so a thread
        accepts and hands each connection to the event loop as a stream pair.
        """

        def __init__(self, handler, path, limit):
            self.handler = handler
            self.path = path
            self.limit = limit
            self.loop = asyncio.get_running_loop()
            self.closing = False
            self.listener = _win_unix_socket(path, "bind")
            self.listener.listen(128)
            self.thread = threading.Thread(target=self._accept, daemon=True)

        def start(self):
            self.thread.start()

        def _accept(self):
            try:
                while True:
                    handle, error = _accept_handle(self.listener)
                    if handle is None:
                        if self.closing or error in _LISTENER_GONE:
                            return
                        # A client that reset before accept, or a momentary lack
                        # of buffers or handles: keep listening.
                        time.sleep(0.05)
                        continue
                    if self.closing:
                        _ws2.closesocket(handle)
                        return
                    conn = _WinUnixSocket(_AF_UNIX, socket.SOCK_STREAM, 0, fileno=handle)
                    try:
                        self.loop.call_soon_threadsafe(self._serve, conn)
                    except RuntimeError:  # The loop already closed.
                        conn.close()
                        return
            finally:
                self.listener.close()

        def _serve(self, conn):
            if self.closing:
                conn.close()
                return
            reader = asyncio.StreamReader(limit=self.limit)
            protocol = asyncio.StreamReaderProtocol(reader, self.handler)
            task = self.loop.create_task(
                self.loop.connect_accepted_socket(lambda: protocol, sock=conn)
            )
            task.add_done_callback(lambda done: done.cancelled() or done.exception())

        def close(self):
            if self.closing:
                return
            self.closing = True
            # Wake the blocking accept with one last connection; the accept
            # thread then closes the listener it owns.
            try:
                connect_unix_socket(self.path).close()
            except OSError:
                self.listener.close()

        async def wait_closed(self):
            await asyncio.to_thread(self.thread.join, 5)
