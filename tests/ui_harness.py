# -*- coding: utf-8 -*-
"""界面端到端自动化：真实启动窗口 + 模拟 Stata，驱动 开始→自动缩托盘→恢复→退出。"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from ctypes import wintypes
from pathlib import Path

from PIL import ImageGrab

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))
DATA = HERE / "_ui_auto"
shutil.rmtree(DATA, ignore_errors=True)
DATA.mkdir(parents=True, exist_ok=True)
os.environ["SGB_DATA_DIR"] = str(DATA)
os.environ.pop("SGB_EXTRA_STATA_PIDS", None)
os.environ.pop("SGB_EXTRA_APP_PIDS", None)
# 默认隔离真实本地 AI；深度模式测试改用 fake_localai 起的假服务
os.environ["SGB_STRATA_DIR"] = str(HERE / "_ui_strata_iso_empty")
os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"

import customtkinter as ctk
import psutil

import app as appmod
import engine
import winmem

PY = sys.executable
SHOTS = HERE / "screenshots"
SHOTS.mkdir(exist_ok=True)


def spawn_dummy(hb: Path, title: str):
    try:
        hb.unlink()
    except FileNotFoundError:
        pass
    p = subprocess.Popen(
        [PY, str(HERE / "dummy_target.py"), str(hb), title],
        creationflags=0x08000000,
    )
    for _ in range(80):
        if hb.exists():
            break
        time.sleep(0.1)
    time.sleep(0.5)
    return p


def grab(title: str, out: Path):
    u = ctypes.WinDLL("user32", use_last_error=True)
    d = ctypes.WinDLL("dwmapi")
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowW.restype = wintypes.HWND
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    hwnd = u.FindWindowW(None, title)
    if not hwnd:
        print("  [shot] window not found:", title)
        return False
    u.ShowWindow(hwnd, 9)
    u.SetWindowPos = getattr(u, "SetWindowPos", None)
    try:
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
    except Exception:
        pass
    try:
        u.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass
    u.SetForegroundWindow(hwnd)
    # 在 Tk 回调里 sleep 会阻塞主循环导致界面不重绘；循环 update 让标签变更真正画出来
    end = time.time() + 0.7
    while time.time() < end:
        try:
            root.update_idletasks()
        except Exception:
            pass
        time.sleep(0.03)
    r = wintypes.RECT()
    r = wintypes.RECT()
    hr = d.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r))
    if hr != 0:
        u.GetWindowRect(hwnd, ctypes.byref(r))
    img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
    img.save(out)
    try:
        u.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
    except Exception:
        pass
    print("  [shot]", out.name, img.size)
    return True


steps = []
failures = []
dummy = None
dummy2 = None
DEEP = os.environ.get("UI_DEEP") == "1"
NO_STATA = os.environ.get("UI_NO_STATA") == "1"
# 记录是否意外弹出“未检测到 Stata”确认框（弹窗会卡住自动化，于是替换成记录后返回 False）
ASKED = {"count": 0, "title": "", "body": ""}
application = None
root = None
fake = None


def log_step(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def fail(msg):
    failures.append(msg)
    log_step("FAIL: " + msg)


def wait_until(cond, then, timeout=8000, what="condition"):
    start = time.time()
    def _poll():
        try:
            ok = cond()
        except Exception:
            ok = False
        if ok:
            then()
        elif (time.time() - start) * 1000 > timeout:
            fail(f"timeout waiting for {what}")
            finish()
        else:
            root.after(80, _poll)
    root.after(80, _poll)


def step1_idle():
    pre = application.pre or {}
    log_step(f"idle: pre stata={[(s['display'], s['pid']) for s in pre.get('stata', [])]} apps={len(pre.get('apps', []))} active={application.active} tray={application.tray_ok} local_ai={pre.get('local_ai')}")
    log_step("idle hint: " + application.idle_hint.cget("text"))
    log_step("idle texts: " + json.dumps({
        "kicker": application.idle_kicker.cget("text"),
        "title": application.idle_title.cget("text"),
        "desc1": application.idle_desc1.cget("text"),
        "desc2": application.idle_desc2.cget("text"),
    }, ensure_ascii=False))
    if NO_STATA:
        if pre.get("stata"):
            fail("expected no Stata in NO_STATA mode, got: " + str(pre.get("stata")))
        if not any(i.get("loaded") for i in ((pre.get("local_ai") or {}).get("big") or [])):
            fail("NO_STATA mode: precheck did not see fake local AI as loaded")
        title = application.idle_title.cget("text")
        desc1 = application.idle_desc1.cget("text")
        if "未检测到 Stata" in title or "未检测到 Stata" in desc1:
            fail("NO_STATA idle still says 未检测到 Stata: " + title + " / " + desc1)
        if "本地 AI" not in title or "显存" not in title:
            fail("NO_STATA idle title should point at local AI/VRAM: " + title)
        if "深度模式" not in application.idle_kicker.cget("text"):
            fail("NO_STATA idle kicker should mention deep mode: " + application.idle_kicker.cget("text"))
        grab(appmod.APP_TITLE, SHOTS / "auto_idle_nostata.png")
    else:
        if not pre.get("stata"):
            fail("idle precheck did not find dummy Stata")
        grab(appmod.APP_TITLE, SHOTS / "auto_idle.png")
    root.after(300, step2_start)


def step2_start():
    log_step("click: on_toggle('ui') -> start")
    t0 = time.time()
    application.on_toggle("ui")
    wait_until(
        lambda: (not application.busy and application.active) or ASKED["count"] > 0,
        lambda: step3_active(t0), timeout=12000, what="start finish",
    )


def step3_active(t0):
    log_step(f"start finished in {time.time()-t0:.2f}s active={application.active}")
    if ASKED["count"] > 0:
        fail(f"unexpected confirm dialog: {ASKED['title']} / {ASKED['body']}")
        finish()
        return
    if not application.active:
        fail("not active after start")
        finish()
        return
    # 立刻截图，赶在自动缩托盘之前（active 后 2.2 秒才隐藏）
    r = application.report or {}
    log_step("report: " + json.dumps({k: r.get(k) for k in ("trimmed_ws_mb", "stata_saved_mb", "stata_count", "stata_suspended_count", "others_count", "others_paused_count", "vram_delta_mb", "freed_avail_mb")}, ensure_ascii=False))
    log_step("UI texts: " + json.dumps({
        "title": application.act_title.cget("text"),
        "desc1": application.act_desc1.cget("text"),
        "desc2": application.act_desc2.cget("text"),
        "vram": application.act_vram.cget("text"),
        "tip": application.act_tip.cget("text"),
    }, ensure_ascii=False))
    if NO_STATA:
        d1 = application.act_desc1.cget("text")
        if "已暂卸本地 AI 模型" not in d1:
            fail("NO_STATA active desc1 should report local AI unloaded: " + d1)
        if "只处理了其他后台程序" in d1:
            fail("NO_STATA active desc1 still says only other apps handled: " + d1)
    elif "Stata 已挂起" not in application.act_desc1.cget("text"):
        fail("active desc1 missing/wrong: " + application.act_desc1.cget("text"))
    if "释放" not in application.act_title.cget("text") and "已腾出" not in application.act_title.cget("text"):
        fail("active title wrong: " + application.act_title.cget("text"))
    suffix = "_deep" if DEEP else ""
    grab(appmod.APP_TITLE, SHOTS / f"auto_active{suffix}.png")
    if DEEP:
        r_now = application.report or {}
        paused_n = int(r_now.get("others_paused_count", 0) or 0)
        if paused_n < 1 or f"已暂停 {paused_n} 个" not in application.act_desc2.cget("text"):
            fail("deep active desc2 missing paused count: " + application.act_desc2.cget("text"))
        if "已暂卸本地 AI 模型" not in application.apps_preview.cget("text"):
            fail("deep active preview missing local ai note: " + application.apps_preview.cget("text"))
        if "本地 AI 模型随后自动重载" not in application.act_tip.cget("text"):
            fail("deep active tip missing ai reload note: " + application.act_tip.cget("text"))
        r2 = application.report or {}
        lai = r2.get("local_ai") or {}
        if not (lai.get("big") and lai["big"][0].get("ok")):
            fail("deep active report missing local_ai unload: " + json.dumps(lai, ensure_ascii=False))
        elif fake is not None and fake.state["loaded"]:
            fail("fake local ai model still loaded after deep start")
        hb2 = HERE / "hb_auto_other.txt"
        snap2 = hb2.read_text(encoding="utf-8").strip()
        time.sleep(0.5)
        if hb2.read_text(encoding="utf-8").strip() != snap2:
            fail("deep-paused background app heartbeat still advancing")
        else:
            log_step("deep-paused background app heartbeat frozen OK")
    # 等到自动缩托盘后检查
    root.after(2600, step4_after_hide)


def step4_after_hide():
    state = root.state()
    log_step(f"after auto-hide window state={state}")
    if state != "withdrawn":
        fail(f"auto-hide failed, state={state}")
    # 进程仍应处于挂起：心跳对比（无 Stata 场景没有 dummy Stata）
    if not NO_STATA:
        hb = HERE / "hb_auto.txt"
        snap = hb.read_text(encoding="utf-8").strip()
        time.sleep(0.5)
        if hb.read_text(encoding="utf-8").strip() != snap:
            fail("dummy heartbeat still advancing while app hidden")
        else:
            log_step("dummy heartbeat frozen OK while hidden")
    else:
        log_step("NO_STATA: skip dummy Stata heartbeat check while hidden")
    application.show_window()
    log_step("click: on_toggle('ui') -> restore")
    t0 = time.time()
    application.on_toggle("ui")
    wait_until(lambda: not application.busy, lambda: step5_restored(t0), timeout=10000, what="restore finish")


def step5_restored(t0):
    log_step(f"restore finished in {time.time()-t0:.2f}s active={application.active}")
    if application.active:
        fail("still active after restore")
        finish()
        return
    log_step("UI texts: " + json.dumps({
        "kicker": application.idle_kicker.cget("text"),
        "title": application.idle_title.cget("text"),
        "desc1": application.idle_desc1.cget("text"),
        "desc2": application.idle_desc2.cget("text"),
        "hint": application.idle_hint.cget("text"),
    }, ensure_ascii=False))
    if application.idle_kicker.cget("text") != "已恢复原状":
        fail("idle kicker not restored: " + application.idle_kicker.cget("text"))
    if DEEP:
        if "本地 AI 模型已重新加载" not in application.idle_hint.cget("text"):
            fail("restored idle hint missing ai reloaded note: " + application.idle_hint.cget("text"))
        if fake is not None and not fake.state["loaded"]:
            fail("fake local ai model not reloaded after restore")
        rel = (application.last_restore or {}).get("ai_reload") or {}
        if not rel.get("ok"):
            fail("restore report ai_reload not ok: " + json.dumps(rel, ensure_ascii=False))
    root.after(400, lambda: step6_shot(t0))


def step6_shot(t0):
    suffix = "_deep" if DEEP else ""
    grab(appmod.APP_TITLE, SHOTS / f"auto_restored{suffix}.png")
    if not NO_STATA:
        hb = HERE / "hb_auto.txt"
        v1 = hb.read_text(encoding="utf-8").strip()
        time.sleep(0.6)
        v2 = hb.read_text(encoding="utf-8").strip()
        if v1 == v2:
            fail("dummy Stata heartbeat not resumed after restore")
        else:
            log_step("dummy Stata heartbeat resumed OK")
    if DEEP:
        hb2 = HERE / "hb_auto_other.txt"
        o1 = hb2.read_text(encoding="utf-8").strip()
        time.sleep(0.5)
        o2 = hb2.read_text(encoding="utf-8").strip()
        if o1 == o2:
            fail("background dummy heartbeat not resumed after restore")
        else:
            log_step("background dummy heartbeat resumed OK")
    root.after(200, finish)


def finish():
    global application
    log_step("finishing; failures=" + str(len(failures)))
    try:
        if application is not None:
            if application.engine.active:
                log_step("finish: restoring active engine")
                try:
                    application.engine.restore()
                except Exception as exc:
                    log_step("finish restore error: " + str(exc))
            application.quitting = True
            application._stop_monitor = True
            application._wake.set()
            try:
                if application.tray_icon is not None:
                    application.tray_icon.stop()
            except Exception:
                pass
        try:
            root.quit()
            root.destroy()
        except Exception:
            pass
    except Exception:
        traceback.print_exc()


def watchdog():
    fail("watchdog timeout (25s)")
    finish()


def _record_ask(title=None, message=None, **kw):
    """替代原生确认框：记录内容并直接返回“否”，避免自动化被模态框卡死。"""
    ASKED["count"] += 1
    ASKED["title"] = title or ""
    ASKED["body"] = message or ""
    return False


def main():
    global dummy, dummy2, application, root, fake
    appmod.messagebox.askyesno = _record_ask
    hb = HERE / "hb_auto.txt"
    if not NO_STATA:
        dummy = spawn_dummy(hb, "Stata/MP 18.0 - 自动验收")
        os.environ["SGB_EXTRA_STATA_PIDS"] = str(dummy.pid)
        log_step(f"dummy pid={dummy.pid} ws={winmem.get_process_working_set(dummy.pid):.0f}MB")
    else:
        # 用户场景：只有本地 AI（Strata）开着，没有 Stata 统计软件
        dummy = None
        os.environ.pop("SGB_EXTRA_STATA_PIDS", None)
        log_step("NO_STATA: no dummy Stata process")
    if DEEP:
        from fake_localai import FakeLocalAI, SMALL

        fake_dir = HERE / "_ui_strata_fake"
        shutil.rmtree(fake_dir, ignore_errors=True)
        fake = FakeLocalAI(loaded=True, small_loaded=[SMALL], unload_delay=0.15, load_delay=0.5).start()
        fake.install_env(fake_dir)
        log_step(f"fake local ai: strata port={fake.strata_port} ollama port={fake.ollama_port}")
        dummy2 = spawn_dummy(HERE / "hb_auto_other.txt", "Chrome - 自动验收后台")
        os.environ["SGB_EXTRA_APP_PIDS"] = str(dummy2.pid)
        log_step(f"other dummy pid={dummy2.pid} ws={winmem.get_process_working_set(dummy2.pid):.0f}MB")
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    root.withdraw()
    application = appmod.StrataBoostApp(root)
    if DEEP:
        application.deep_var.set(True)
        application._on_deep_toggle()
    root.after(80, application.show_window)
    root.after(3600, step1_idle)
    root.after(30000, watchdog)
    root.mainloop()
    log_step("mainloop exited")


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            if application is not None and application.engine.active:
                application.engine.restore()
        except Exception:
            pass
        if dummy is not None:
            try:
                dummy.terminate()
                dummy.wait(timeout=3)
            except Exception:
                try:
                    dummy.kill()
                except Exception:
                    pass
        if dummy2 is not None:
            try:
                dummy2.terminate()
                dummy2.wait(timeout=3)
            except Exception:
                try:
                    dummy2.kill()
                except Exception:
                    pass
        if fake is not None:
            fake.stop()
            log_step("fake local ai stopped")
    print("\nUI AUTOMATION " + ("PASSED" if not failures else "FAILED: " + "; ".join(failures)))
    sys.exit(0 if not failures else 1)
