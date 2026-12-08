"""Windows API helpers for Port Monitor (ctypes only - nothing to install, no admin rights needed).

tcp_table()            every TCP socket with its owning process (what `netstat -ano` shows)
process_table()        pid -> (parent pid, exe name) for every running process
details(pid)           program path, command line, working folder, account, whether we may stop it
usage(pid)             start time, CPU seconds used so far, memory in use
services()             pid -> [(service name, display name)] for running Windows services
file_info(path)        a program's description / product / company from its version resource
visible_window_pids()  processes that have a visible window on screen
"""
from __future__ import annotations

import ctypes
import socket
import struct
from ctypes import wintypes as wt

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
version = ctypes.WinDLL("version", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)


def _fn(dll, name, restype, *argtypes):
    f = getattr(dll, name)
    f.restype = restype
    f.argtypes = argtypes
    return f


HANDLE = ctypes.c_void_p
PFILETIME = ctypes.POINTER(wt.FILETIME)
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

CloseHandle = _fn(kernel32, "CloseHandle", wt.BOOL, HANDLE)
OpenProcess = _fn(kernel32, "OpenProcess", HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
GetCurrentProcess = _fn(kernel32, "GetCurrentProcess", HANDLE)
GetProcessTimes = _fn(kernel32, "GetProcessTimes", wt.BOOL, HANDLE, PFILETIME, PFILETIME, PFILETIME, PFILETIME)
QueryFullProcessImageNameW = _fn(kernel32, "QueryFullProcessImageNameW", wt.BOOL, HANDLE, wt.DWORD, wt.LPWSTR,
                                 ctypes.POINTER(wt.DWORD))
ReadProcessMemory = _fn(kernel32, "ReadProcessMemory", wt.BOOL, HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
CreateToolhelp32Snapshot = _fn(kernel32, "CreateToolhelp32Snapshot", HANDLE, wt.DWORD, wt.DWORD)
Process32FirstW = _fn(kernel32, "Process32FirstW", wt.BOOL, HANDLE, ctypes.c_void_p)
Process32NextW = _fn(kernel32, "Process32NextW", wt.BOOL, HANDLE, ctypes.c_void_p)
K32GetProcessMemoryInfo = _fn(kernel32, "K32GetProcessMemoryInfo", wt.BOOL, HANDLE, ctypes.c_void_p, wt.DWORD)
LocalFree = _fn(kernel32, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
NtQueryInformationProcess = _fn(ntdll, "NtQueryInformationProcess", ctypes.c_long, HANDLE, ctypes.c_int,
                                ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG))
GetExtendedTcpTable = _fn(iphlpapi, "GetExtendedTcpTable", wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD),
                          wt.BOOL, wt.ULONG, ctypes.c_int, wt.ULONG)
OpenProcessToken = _fn(advapi32, "OpenProcessToken", wt.BOOL, HANDLE, wt.DWORD, ctypes.POINTER(HANDLE))
GetTokenInformation = _fn(advapi32, "GetTokenInformation", wt.BOOL, HANDLE, ctypes.c_int, ctypes.c_void_p,
                          wt.DWORD, ctypes.POINTER(wt.DWORD))
ConvertSidToStringSidW = _fn(advapi32, "ConvertSidToStringSidW", wt.BOOL, ctypes.c_void_p,
                             ctypes.POINTER(ctypes.c_void_p))
OpenSCManagerW = _fn(advapi32, "OpenSCManagerW", HANDLE, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD)
EnumServicesStatusExW = _fn(advapi32, "EnumServicesStatusExW", wt.BOOL, HANDLE, ctypes.c_int, wt.DWORD, wt.DWORD,
                            ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
                            ctypes.POINTER(wt.DWORD), wt.LPCWSTR)
CloseServiceHandle = _fn(advapi32, "CloseServiceHandle", wt.BOOL, HANDLE)
GetFileVersionInfoSizeW = _fn(version, "GetFileVersionInfoSizeW", wt.DWORD, wt.LPCWSTR, ctypes.POINTER(wt.DWORD))
GetFileVersionInfoW = _fn(version, "GetFileVersionInfoW", wt.BOOL, wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p)
VerQueryValueW = _fn(version, "VerQueryValueW", wt.BOOL, ctypes.c_void_p, wt.LPCWSTR,
                     ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT))
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
EnumWindows = _fn(user32, "EnumWindows", wt.BOOL, WNDENUMPROC, wt.LPARAM)
IsWindowVisible = _fn(user32, "IsWindowVisible", wt.BOOL, wt.HWND)
GetWindowTextLengthW = _fn(user32, "GetWindowTextLengthW", ctypes.c_int, wt.HWND)
GetWindowThreadProcessId = _fn(user32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
MessageBoxW = _fn(user32, "MessageBoxW", ctypes.c_int, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT)

PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
EPOCH_1601 = 11644473600  # seconds between 1601-01-01 (FILETIME) and 1970-01-01 (Unix time)

# ------------------------------------------------------------------------------------------- TCP table
AF_INET, AF_INET6 = 2, 23
TCP_TABLE_OWNER_PID_ALL = 5
STATES = {1: "CLOSED", 2: "LISTEN", 3: "SYN_SENT", 4: "SYN_RCVD", 5: "ESTABLISHED", 6: "FIN_WAIT1",
          7: "FIN_WAIT2", 8: "CLOSE_WAIT", 9: "CLOSING", 10: "LAST_ACK", 11: "TIME_WAIT", 12: "DELETE_TCB"}


def _raw_table(af: int) -> bytes:
    size = wt.DWORD(0)
    GetExtendedTcpTable(None, ctypes.byref(size), False, af, TCP_TABLE_OWNER_PID_ALL, 0)
    for _ in range(5):
        buf = ctypes.create_string_buffer(size.value + 8192)
        size = wt.DWORD(len(buf))
        rc = GetExtendedTcpTable(buf, ctypes.byref(size), False, af, TCP_TABLE_OWNER_PID_ALL, 0)
        if rc == 0:
            return buf.raw
        if rc != 122:  # anything but ERROR_INSUFFICIENT_BUFFER (the table grew meanwhile) is final
            break
    return b""


def tcp_table() -> list[dict]:
    """Every TCP socket: {state, laddr, lport, raddr, rport, pid}. Listening sockets have state LISTEN;
    a socket closed in the last few minutes lingers as TIME_WAIT owned by pid 0."""
    rows = []
    raw = _raw_table(AF_INET)
    if raw:
        for i in range(struct.unpack_from("<I", raw, 0)[0]):
            st, la, lp, ra, rp, pid = struct.unpack_from("<6I", raw, 4 + i * 24)
            rows.append({"state": STATES.get(st, str(st)),
                         "laddr": socket.inet_ntoa(struct.pack("<I", la)), "lport": socket.ntohs(lp & 0xFFFF),
                         "raddr": socket.inet_ntoa(struct.pack("<I", ra)), "rport": socket.ntohs(rp & 0xFFFF),
                         "pid": pid})
    raw = _raw_table(AF_INET6)
    if raw:
        for i in range(struct.unpack_from("<I", raw, 0)[0]):
            off = 4 + i * 56
            lp = struct.unpack_from("<I", raw, off + 20)[0]
            rp, st, pid = struct.unpack_from("<3I", raw, off + 44)
            rows.append({"state": STATES.get(st, str(st)),
                         "laddr": socket.inet_ntop(socket.AF_INET6, raw[off:off + 16]),
                         "lport": socket.ntohs(lp & 0xFFFF),
                         "raddr": socket.inet_ntop(socket.AF_INET6, raw[off + 24:off + 40]),
                         "rport": socket.ntohs(rp & 0xFFFF), "pid": pid})
    return rows


# ------------------------------------------------------------------------------------------- processes
class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def process_table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe name) for every running process."""
    snap = CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}
    out = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        ok = Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = Process32NextW(snap, ctypes.byref(entry))
    finally:
        CloseHandle(snap)
    return out


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", ctypes.c_void_p)]


class PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                ("UniqueProcessId", ctypes.c_size_t), ("InheritedFromUniqueProcessId", ctypes.c_size_t)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [
        (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                       "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                       "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]


def _seconds(ft: wt.FILETIME) -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7


def _image(h) -> str | None:
    buf = ctypes.create_unicode_buffer(1024)
    n = wt.DWORD(len(buf))
    return buf.value if QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None


def _cmdline(h) -> str | None:
    size = wt.ULONG(0)
    buf = ctypes.create_string_buffer(4096)
    st = NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(size)) & 0xFFFFFFFF  # ProcessCommandLineInformation
    if st in (0xC0000004, 0xC0000023, 0x80000005) and size.value:  # buffer too small: ask again with the size it wants
        buf = ctypes.create_string_buffer(size.value + 16)
        st = NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(size)) & 0xFFFFFFFF
    if st != 0:
        return None
    us = UNICODE_STRING.from_buffer(buf)
    return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer and us.Length else ""


def _read(h, addr: int, n: int) -> bytes | None:
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t(0)
    if not ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
        return None
    return buf.raw


def _cwd(h) -> str | None:
    """The folder the process was started in (PEB -> ProcessParameters -> CurrentDirectory, 64-bit layout)."""
    pbi = PROCESS_BASIC_INFORMATION()
    if NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), None) != 0 or not pbi.PebBaseAddress:
        return None
    raw = _read(h, pbi.PebBaseAddress + 0x20, 8)
    if not raw:
        return None
    params = struct.unpack("<Q", raw)[0]
    raw = _read(h, params + 0x38, 16) if params else None
    if not raw:
        return None
    length, _maxlen, _pad, buffer = struct.unpack("<HHIQ", raw)
    if not buffer or not length or length > 8192:
        return None
    raw = _read(h, buffer, length)
    if not raw:
        return None
    path = raw.decode("utf-16-le", "replace")
    return path[:-1] if len(path) > 3 and path.endswith(("\\", "/")) else path


def _sid(h) -> str | None:
    tok = HANDLE()
    if not OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
        return None
    try:
        n = wt.DWORD(0)
        GetTokenInformation(tok, 1, None, 0, ctypes.byref(n))  # TokenUser
        if not n.value:
            return None
        buf = ctypes.create_string_buffer(n.value)
        if not GetTokenInformation(tok, 1, buf, n, ctypes.byref(n)):
            return None
        psid = ctypes.c_void_p.from_buffer(buf).value
        text = ctypes.c_void_p()
        if not ConvertSidToStringSidW(psid, ctypes.byref(text)):
            return None
        try:
            return ctypes.wstring_at(text.value)
        finally:
            LocalFree(text)
    finally:
        CloseHandle(tok)


def my_sid() -> str | None:
    return _sid(GetCurrentProcess())


def details(pid: int) -> dict:
    """What can be learned about a process without admin rights; fields stay None when Windows says no."""
    info = {"path": None, "cmd": None, "cwd": None, "sid": None, "can_stop": False}
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid) or \
        OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return info
    try:
        info["path"] = _image(h)
        info["cmd"] = _cmdline(h)
        info["cwd"] = _cwd(h)
        info["sid"] = _sid(h)
    finally:
        CloseHandle(h)
    t = OpenProcess(PROCESS_TERMINATE, False, pid)
    if t:
        info["can_stop"] = True
        CloseHandle(t)
    return info


def usage(pid: int) -> tuple[float, float, int] | None:
    """(started as Unix time, CPU seconds used so far, memory in use in bytes), or None if not readable."""
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid) or \
        OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        c, e, k, u = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        if not GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        mem = PROCESS_MEMORY_COUNTERS()
        mem.cb = ctypes.sizeof(mem)
        ws = mem.WorkingSetSize if K32GetProcessMemoryInfo(h, ctypes.byref(mem), mem.cb) else 0
        return _seconds(c) - EPOCH_1601, _seconds(k) + _seconds(u), ws
    finally:
        CloseHandle(h)


# ------------------------------------------------------------------------------------------- services
class SERVICE_STATUS_PROCESS(ctypes.Structure):
    _fields_ = [(n, wt.DWORD) for n in ("dwServiceType", "dwCurrentState", "dwControlsAccepted", "dwWin32ExitCode",
                                        "dwServiceSpecificExitCode", "dwCheckPoint", "dwWaitHint", "dwProcessId",
                                        "dwServiceFlags")]


class ENUM_SERVICE_STATUS_PROCESSW(ctypes.Structure):
    _fields_ = [("lpServiceName", ctypes.c_wchar_p), ("lpDisplayName", ctypes.c_wchar_p),
                ("Status", SERVICE_STATUS_PROCESS)]


def services() -> dict[int, list[tuple[str, str]]]:
    """pid -> [(service name, display name)] for every running Windows service."""
    out: dict[int, list[tuple[str, str]]] = {}
    scm = OpenSCManagerW(None, None, 0x0004)  # SC_MANAGER_ENUMERATE_SERVICE
    if not scm:
        return out
    try:
        resume = wt.DWORD(0)
        for _ in range(20):
            need, count = wt.DWORD(0), wt.DWORD(0)
            EnumServicesStatusExW(scm, 0, 0x30, 0x1, None, 0, ctypes.byref(need), ctypes.byref(count),
                                  ctypes.byref(resume), None)
            if not need.value:
                break
            buf = ctypes.create_string_buffer(need.value)
            ok = EnumServicesStatusExW(scm, 0, 0x30, 0x1, buf, need.value, ctypes.byref(need),
                                       ctypes.byref(count), ctypes.byref(resume), None)
            more = not ok and ctypes.get_last_error() == 234  # ERROR_MORE_DATA
            if not ok and not more:
                break
            arr = ctypes.cast(buf, ctypes.POINTER(ENUM_SERVICE_STATUS_PROCESSW))
            for i in range(count.value):
                s = arr[i]
                if s.Status.dwProcessId:
                    out.setdefault(s.Status.dwProcessId, []).append((s.lpServiceName or "", s.lpDisplayName or ""))
            if not more:
                break
    finally:
        CloseServiceHandle(scm)
    return out


# ------------------------------------------------------------------------------------------- misc
def file_info(path: str) -> dict:
    """{description, product, company} from a program's version resource (missing keys when absent)."""
    try:
        size = GetFileVersionInfoSizeW(path, None)
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not GetFileVersionInfoW(path, 0, size, buf):
            return {}
        ptr, n = ctypes.c_void_p(), wt.UINT(0)
        pairs = []
        if VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) and n.value >= 4:
            data = ctypes.string_at(ptr.value, n.value)
            pairs = [struct.unpack_from("<HH", data, i) for i in range(0, n.value - 3, 4)]
        pairs += [(0x0409, 0x04B0), (0x0409, 0x04E4), (0x0000, 0x04B0)]
        out = {}
        for key, field in (("description", "FileDescription"), ("product", "ProductName"),
                           ("company", "CompanyName")):
            for lang, cp in pairs:
                sub = "\\StringFileInfo\\%04x%04x\\%s" % (lang, cp, field)
                if VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(n)) and n.value > 1:
                    text = ctypes.wstring_at(ptr.value, n.value - 1).strip()
                    if text:
                        out[key] = text
                        break
        return out
    except OSError:
        return {}


def visible_window_pids() -> set[int]:
    """Processes that own a visible, titled top-level window (i.e. something you can see on screen)."""
    pids: set[int] = set()

    @WNDENUMPROC
    def visit(hwnd, _lparam):
        if IsWindowVisible(hwnd) and GetWindowTextLengthW(hwnd) > 0:
            pid = wt.DWORD()
            GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True

    EnumWindows(visit, 0)
    return pids


def message_box(text: str, title: str = "Port Monitor", icon: int = 0x30) -> None:
    MessageBoxW(None, text, title, icon)
