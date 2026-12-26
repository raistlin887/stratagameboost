# -*- coding: utf-8 -*-
"""抓取指定标题窗口的截图（用于界面验收）。"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PIL import ImageGrab

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SwitchToThisWindow.restype = None


def snap(title: str, out: str, pad: int = 0) -> bool:
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        print("window not found:", title)
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    try:
        user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.45)
    rect = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
    if hr != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    bbox = (rect.left - pad, rect.top - pad, rect.right + pad, rect.bottom + pad)
    img = ImageGrab.grab(bbox=bbox, all_screens=True)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print("saved", out, img.size, bbox)
    return True


if __name__ == "__main__":
    title = sys.argv[1] if len(sys.argv) > 1 else "Strata 让路助手"
    out = sys.argv[2] if len(sys.argv) > 2 else "tests/screenshots/window.png"
    snap(title, out)
