# -*- coding: utf-8 -*-
"""Windows 底层内存 / 进程 / 窗口操作封装（纯 ctypes，无第三方原生依赖）。"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Optional

import psutil

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    SIZE_T = ctypes.c_size_t
    ULONG_PTR = ctypes.c_size_t

    PROCESS_SUSPEND_RESUME = 0x0800
    PROCESS_SET_QUOTA = 0x0100
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_ACCESS = (
        PROCESS_SUSPEND_RESUME | PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION
    )
    # EmptyWorkingSet 只需要 SET_QUOTA + QUERY_INFORMATION；普通权限也能回收
    # 自己用户名下的进程（例如本地 AI 服务），不需要管理员。
    PROCESS_TRIM_ACCESS = PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION

    TOKEN_ADJUST_PRIVILEGES = 0x0020
    TOKEN_QUERY = 0x0008
    SE_PRIVILEGE_ENABLED = 0x00000002

    GWL_EXSTYLE = -20
    GW_OWNER = 4
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000
    DWMWA_CLOAKED = 14

    SW_SHOWNOACTIVATE = 4
    SW_SHOWMAXIMIZED = 3
    SW_SHOWMINNOACTIVE = 7
    SW_MINIMIZE = 6
    SW_RESTORE = 9

    MEMORY_LIST_INFORMATION = 0x50
    MEMORY_EMPTY_WORKING_SETS = 2
    MEMORY_FLUSH_MODIFIED_LIST = 3
    MEMORY_PURGE_STANDBY_LIST = 4
    MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST = 5

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [
            ("PrivilegeCount", wintypes.DWORD),
            ("Privileges", LUID_AND_ATTRIBUTES * 1),
        ]

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", SIZE_T),
            ("WorkingSetSize", SIZE_T),
            ("QuotaPeakPagedPoolUsage", SIZE_T),
            ("QuotaPagedPoolUsage", SIZE_T),
            ("QuotaPeakNonPagedPoolUsage", SIZE_T),
            ("QuotaNonPagedPoolUsage", SIZE_T),
            ("PagefileUsage", SIZE_T),
            ("PeakPagefileUsage", SIZE_T),
        ]

    # ---- 函数签名 ----
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.SetSystemFileCacheSize.argtypes = [SIZE_T, SIZE_T, wintypes.DWORD]
    kernel32.SetSystemFileCacheSize.restype = wintypes.BOOL
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
    kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    kernel32.GetTickCount64.argtypes = []
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong

    ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtSuspendProcess.restype = wintypes.LONG
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.restype = wintypes.LONG
    ntdll.NtSetSystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong]
    ntdll.NtSetSystemInformation.restype = wintypes.LONG

    psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
    psapi.EmptyWorkingSet.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(LUID)]
    advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(TOKEN_PRIVILEGES),
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindowAsync.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short

    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = wintypes.LONG
    shell32.IsUserAnAdmin.argtypes = []
    shell32.IsUserAnAdmin.restype = wintypes.BOOL

    CREATE_NO_WINDOW = 0x08000000
else:  # 仅用于语法检查/非 Windows 开发
    CREATE_NO_WINDOW = 0


# --------------------------------------------------------------------------
# 权限
# --------------------------------------------------------------------------
def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def _enable_privilege(name: str) -> bool:
    if not IS_WINDOWS:
        return False
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(token)):
        return False
    try:
        luid = LUID()
        if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = TOKEN_PRIVILEGES()
        tp.PrivilegeCount = 1
        tp.Privileges[0].Luid = luid
        tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
        if not advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None):
            return False
        return ctypes.get_last_error() == 0
    finally:
        kernel32.CloseHandle(token)


def enable_privileges() -> dict:
    result = {}
    for name in (
        "SeDebugPrivilege",
        "SeProfileSingleProcessPrivilege",
        "SeIncreaseQuotaPrivilege",
    ):
        result[name] = _enable_privilege(name)
    return result


# --------------------------------------------------------------------------
# 系统内存 / 显存
# --------------------------------------------------------------------------
def get_memory_status() -> dict:
    """返回物理内存状态（单位 MB）。"""
    if not IS_WINDOWS:
        return {"total_mb": 0.0, "avail_mb": 0.0, "used_mb": 0.0, "percent": 0.0}
    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return {"total_mb": 0.0, "avail_mb": 0.0, "used_mb": 0.0, "percent": 0.0}
    total = st.ullTotalPhys / (1024 * 1024)
    avail = st.ullAvailPhys / (1024 * 1024)
    used = total - avail
    return {
        "total_mb": round(total, 1),
        "avail_mb": round(avail, 1),
        "used_mb": round(used, 1),
        "percent": round((used / total * 100.0) if total else 0.0, 1),
    }


def query_vram() -> Optional[dict]:
    """通过 nvidia-smi 读取显存，单位 MB；不可用时返回 None。"""
    if not IS_WINDOWS:
        return None
    exe = shutil.which("nvidia-smi") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"
    )
    if not os.path.exists(exe):
        return None
    try:
        out = subprocess.run(
            [
                exe,
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if out.returncode != 0:
            return None
        used = total = 0.0
        for line in out.stdout.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 2:
                continue
            try:
                used += float(parts[0])
                total += float(parts[1])
            except ValueError:
                continue
        if total <= 0:
            return None
        return {"used_mb": round(used, 1), "total_mb": round(total, 1), "percent": round(used / total * 100, 1)}
    except Exception:
        return None


# --------------------------------------------------------------------------
# 进程挂起 / 恢复 / 工作集回收
# --------------------------------------------------------------------------
def process_create_time(pid: int) -> Optional[float]:
    """用 Win32 API 读取进程创建时间（Unix 秒），失败返回 None。"""
    if not IS_WINDOWS:
        return None
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return None
    try:
        c, e, k, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        ticks = (c.dwHighDateTime << 32) | c.dwLowDateTime
        return (ticks - 116444736000000000) / 10_000_000.0
    finally:
        kernel32.CloseHandle(h)


def _open_process_rw(pid: int, access: int, create_time: Optional[float] = None):
    """按指定权限打开进程并校验创建时间，防止 PID 复用误操作。"""
    if not IS_WINDOWS:
        return None
    try:
        if create_time is not None:
            p = psutil.Process(int(pid))
            if abs(p.create_time() - float(create_time)) > 0.05:
                return None
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return None
    h = kernel32.OpenProcess(access, False, int(pid))
    return h or None


def _open_process(pid: int, create_time: Optional[float] = None):
    return _open_process_rw(pid, PROCESS_ACCESS, create_time)


def suspend_process(pid: int, create_time: Optional[float] = None) -> bool:
    if not IS_WINDOWS:
        return False
    h = _open_process(pid, create_time)
    if not h:
        return False
    try:
        return ntdll.NtSuspendProcess(h) == 0
    finally:
        kernel32.CloseHandle(h)


def resume_process(pid: int, create_time: Optional[float] = None) -> bool:
    if not IS_WINDOWS:
        return False
    h = _open_process(pid, create_time)
    if not h:
        return False
    try:
        return ntdll.NtResumeProcess(h) == 0
    finally:
        kernel32.CloseHandle(h)


def trim_process(pid: int, create_time: Optional[float] = None) -> bool:
    """回收单个进程工作集（页面进入待机列表，进程本身继续运行）。"""
    if not IS_WINDOWS:
        return False
    h = _open_process_rw(pid, PROCESS_TRIM_ACCESS, create_time)
    if not h:
        return False
    try:
        return bool(psapi.EmptyWorkingSet(h))
    finally:
        kernel32.CloseHandle(h)


def trim_current_process() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(psapi.EmptyWorkingSet(kernel32.GetCurrentProcess()))
    except Exception:
        return False


def list_process_memory() -> dict[int, float]:
    """一次性读取所有进程的工作集（MB）。

    逐进程调用 GetProcessMemoryInfo 在带安全软件钩子的机器上可能要 4 秒以上，
    而 tasklist 一次快照约 0.6 秒，适合“回收前后各拍一次”的对比统计。
    """
    if not IS_WINDOWS:
        return {}
    try:
        tasklist = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tasklist.exe")
        if not os.path.exists(tasklist):
            tasklist = "tasklist"
        cp = subprocess.run(
            [tasklist, "/fo", "csv", "/nh"],
            capture_output=True,
            timeout=8,
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if cp.returncode != 0:
            return {}
        text = cp.stdout.decode("mbcs", errors="replace")
    except Exception:
        return {}
    result: dict[int, float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('"'): 
            continue
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[1])
        except ValueError:
            continue
        raw = parts[-1]
        # 去掉千位分隔符与单位（K / KB / 字节保留首个数字段）
        digits = re.sub(r"[^\d]", "", raw.split()[0]) if raw.split() else ""
        if not digits:
            continue
        try:
            result[pid] = int(digits) / 1024.0
        except ValueError:
            continue
    return result


def get_process_working_set(pid: int, create_time: Optional[float] = None) -> float:
    """返回进程工作集 MB；无法读取时返回 0。"""
    if not IS_WINDOWS:
        return 0.0
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        try:
            p = psutil.Process(int(pid))
            if create_time is not None and abs(p.create_time() - float(create_time)) > 0.05:
                return 0.0
            return p.memory_info().rss / (1024 * 1024)
        except Exception:
            return 0.0
    try:
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        if not psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            return 0.0
        return pmc.WorkingSetSize / (1024 * 1024)
    finally:
        kernel32.CloseHandle(h)


# --------------------------------------------------------------------------
# 系统级清理（需要管理员）
# --------------------------------------------------------------------------
def clear_system_file_cache() -> tuple[bool, str]:
    """清空系统文件缓存工作集，需要 SeIncreaseQuotaPrivilege。"""
    if not IS_WINDOWS:
        return False, "not windows"
    try:
        _enable_privilege("SeIncreaseQuotaPrivilege")
        ok = bool(kernel32.SetSystemFileCacheSize(SIZE_T(-1), SIZE_T(-1), 0))
        if ok:
            return True, "ok"
        return False, f"winerror {ctypes.get_last_error()}"
    except Exception as exc:  # pragma: no cover
        return False, str(exc)


def _system_memory_command(cmd: int) -> tuple[bool, str]:
    """向内核发出系统级内存列表命令（需要管理员+特权）。"""
    if not IS_WINDOWS:
        return False, "not windows"
    try:
        _enable_privilege("SeProfileSingleProcessPrivilege")
        val = wintypes.ULONG(cmd)
        status = ntdll.NtSetSystemInformation(
            MEMORY_LIST_INFORMATION, ctypes.byref(val), ctypes.sizeof(val)
        )
        if status == 0:
            return True, "ok"
        return False, f"ntstatus 0x{status & 0xFFFFFFFF:08X}"
    except Exception as exc:  # pragma: no cover
        return False, str(exc)


def empty_all_working_sets() -> tuple[bool, str]:
    """清空所有进程的工作集（RAMMap 的 Empty Working Sets）。"""
    return _system_memory_command(MEMORY_EMPTY_WORKING_SETS)


def flush_modified_list() -> tuple[bool, str]:
    """把已修改页面写回并移入待机列表。"""
    return _system_memory_command(MEMORY_FLUSH_MODIFIED_LIST)


def purge_standby_list() -> tuple[bool, str]:
    """丢弃待机列表中的干净页面（需要 SeProfileSingleProcessPrivilege）。"""
    return _system_memory_command(MEMORY_PURGE_STANDBY_LIST)


def purge_low_priority_standby_list() -> tuple[bool, str]:
    return _system_memory_command(MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST)


def reclaim_system_memory(passes: int = 2) -> dict:
    """系统级内存回收：清工作集 → 写回修改页 → 清待机列表 → 清文件缓存。

    需要管理员权限；返回每一步是否成功，供界面如实提示。
    """
    result: dict = {
        "admin": is_admin(),
        "passes": 0,
        "empty_working_sets": False,
        "flush_modified": False,
        "standby_purged": False,
        "standby_low_purged": False,
        "file_cache_cleared": False,
        "messages": {},
    }
    if not result["admin"]:
        result["messages"]["msg"] = "not admin"
        return result
    for _ in range(max(1, int(passes))):
        ok_ws, m_ws = empty_all_working_sets()
        ok_fm, m_fm = flush_modified_list()
        ok_sb, m_sb = purge_standby_list()
        ok_lp, m_lp = purge_low_priority_standby_list()
        ok_fc, m_fc = clear_system_file_cache()
        result["passes"] += 1
        result["empty_working_sets"] = bool(result["empty_working_sets"] or ok_ws)
        result["flush_modified"] = bool(result["flush_modified"] or ok_fm)
        result["standby_purged"] = bool(result["standby_purged"] or ok_sb)
        result["standby_low_purged"] = bool(result["standby_low_purged"] or ok_lp)
        result["file_cache_cleared"] = bool(result["file_cache_cleared"] or ok_fc)
        result["messages"] = {
            "empty_working_sets": m_ws,
            "flush_modified": m_fm,
            "standby": m_sb,
            "standby_low": m_lp,
            "file_cache": m_fc,
        }
        time.sleep(0.22)
    return result


# --------------------------------------------------------------------------
# 窗口枚举与最小化/恢复
# --------------------------------------------------------------------------
@dataclass
class WindowInfo:
    hwnd: int
    pid: int
    title: str
    minimized: bool = False
    maximized: bool = False


def _is_cloaked(hwnd: int) -> bool:
    try:
        cloaked = ctypes.c_int(0)
        hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def enumerate_app_windows() -> list[WindowInfo]:
    """枚举所有可见、带标题、未隐藏（非 UWP 挂起）的顶层主窗口。"""
    if not IS_WINDOWS:
        return []
    result: list[WindowInfo] = []

    @WNDENUMPROC
    def _cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindow(hwnd, GW_OWNER):
                return True
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW or ex & WS_EX_NOACTIVATE:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 2)
            user32.GetWindowTextW(hwnd, buf, length + 2)
            title = buf.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return True
            if _is_cloaked(hwnd):
                return True
            result.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    pid=int(pid.value),
                    title=title,
                    minimized=bool(user32.IsIconic(hwnd)),
                    maximized=bool(user32.IsZoomed(hwnd)),
                )
            )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        pass
    return result


def get_windows_for_pid(pid: int) -> list[WindowInfo]:
    return [w for w in enumerate_app_windows() if w.pid == int(pid)]


def minimize_windows(windows: list[dict], pause_between: float = 0.0) -> int:
    """最小化记录中尚未最小化的窗口，并标记 minimized_this_time。返回实际最小化数量。"""
    changed = 0
    for item in windows:
        if item.get("minimized_this_time"):
            continue
        if item.get("minimized"):
            continue
        hwnd = item.get("hwnd")
        if not hwnd or not user32.IsWindow(hwnd):
            continue
        user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
        item["minimized_this_time"] = True
        changed += 1
        if pause_between:
            time.sleep(pause_between)
    return changed


def restore_windows(windows: list[dict]) -> int:
    """恢复由我们最小化的窗口；原本就最小化的窗口不弹出。"""
    changed = 0
    for item in windows:
        if not item.get("minimized_this_time"):
            continue
        hwnd = item.get("hwnd")
        if not hwnd or not user32.IsWindow(hwnd):
            continue
        if item.get("maximized"):
            user32.ShowWindowAsync(hwnd, SW_SHOWMAXIMIZED)
        else:
            user32.ShowWindowAsync(hwnd, SW_SHOWNOACTIVATE)
        changed += 1
    return changed


def key_is_down(vk: int) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def windows_of_pid(pid: int) -> list[dict]:
    """当前 pid 的窗口信息转成可持久化 dict 列表。"""
    return [
        {
            "hwnd": w.hwnd,
            "title": w.title,
            "minimized": w.minimized,
            "maximized": w.maximized,
            "minimized_this_time": False,
        }
        for w in get_windows_for_pid(pid)
    ]
