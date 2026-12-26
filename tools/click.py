# -*- coding: utf-8 -*-
"""按窗口内相对坐标点击（用于界面自动化验收）。"""
import ctypes
import sys
import time
from ctypes import wintypes

ctypes.windll.user32.SetProcessDPIAware()
user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]


def click(title: str, fx: float, fy: float, wait: float = 0.0):
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        print("window not found")
        return False
    user32.ShowWindow(hwnd, 9)
    try:
        user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.35)
    rect = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
    if hr != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    x = int(rect.left + (rect.right - rect.left) * fx)
    y = int(rect.top + (rect.bottom - rect.top) * fy)
    user32.SetCursorPos(x, y)
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.04)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    print(f"clicked {x},{y} (fx={fx}, fy={fy})")
    if wait:
        time.sleep(wait)
    return True


if __name__ == "__main__":
    title = sys.argv[1]
    fx = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
    fy = float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
    wait = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
    click(title, fx, fy, wait)
