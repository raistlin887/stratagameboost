# -*- coding: utf-8 -*-
"""核心逻辑实测：挂起/恢复、工作集回收、心跳冻结、深度暂停其他程序。"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
DATA = HERE / "_test_data"
DATA.mkdir(exist_ok=True)
os.environ["SGB_DATA_DIR"] = str(DATA)
for f in DATA.glob("*"):
    try:
        f.unlink()
    except Exception:
        pass

# 隔离真实本地 AI：默认指向空目录与不可达端口，避免测试误卸用户正在用的模型
_STRATA_ISO = HERE / "_test_strata_iso"
shutil.rmtree(_STRATA_ISO, ignore_errors=True)
_STRATA_ISO.mkdir(exist_ok=True)
os.environ["SGB_STRATA_DIR"] = str(_STRATA_ISO)
os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"

import psutil
import winmem
import engine

PY = sys.executable
CREATE_NO_WINDOW = 0x08000000


def spawn(hb: Path, title: str):
    try:
        hb.unlink()
    except FileNotFoundError:
        pass
    p = subprocess.Popen([PY, str(HERE / "dummy_target.py"), str(hb), title], creationflags=CREATE_NO_WINDOW)
    for _ in range(80):
        if hb.exists():
            break
        time.sleep(0.1)
    time.sleep(0.4)
    return p


def hb_val(hb: Path):
    try:
        return hb.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def wait_hb_change(hb: Path, old: str, timeout=2.5):
    end = time.time() + timeout
    while time.time() < end:
        if hb_val(hb) != old and hb.exists():
            return True
        time.sleep(0.05)
    return False


def run_scenario(name: str, as_stata: bool):
    print(f"\n===== {name} =====")
    os.environ["SGB_EXTRA_STATA_PIDS"] = ""
    os.environ["SGB_EXTRA_APP_PIDS"] = ""
    hb = HERE / f"hb_{name}.txt"
    proc = spawn(hb, "Stata/MP 18.0 - 自动化测试" if as_stata else "Chrome - 测试后台")
    if as_stata:
        os.environ["SGB_EXTRA_STATA_PIDS"] = str(proc.pid)
    else:
        os.environ["SGB_EXTRA_APP_PIDS"] = str(proc.pid)
    eng = None
    try:
        p = psutil.Process(proc.pid)
        hb0 = hb_val(hb)
        assert hb0, "dummy heartbeat not started"
        ws0 = winmem.get_process_working_set(proc.pid, p.create_time())
        wins0 = winmem.get_windows_for_pid(proc.pid)
        print(f"dummy pid={proc.pid} ws={ws0:.0f}MB windows={len(wins0)} title={[w.title for w in wins0]}")
        assert any(w.title for w in wins0), "dummy window not visible"

        eng = engine.Engine()
        pre = eng.precheck()
        if as_stata:
            assert any(s["pid"] == proc.pid for s in pre["stata"]), f"stata not discovered: {pre['stata']}"
            print("precheck: Stata discovered OK")
        else:
            assert any(a["pid"] == proc.pid for a in pre["apps"]), f"other app not discovered: {[a['display'] for a in pre['apps']]}"
            print("precheck: background app discovered OK")

        rep = eng.start(deep_pause=not as_stata)
        print("start report:", {k: rep[k] for k in ("freed_avail_mb", "trimmed_ws_mb", "stata_saved_mb", "others_saved_mb", "explorer_saved_mb", "stata_count", "stata_suspended_count", "others_count", "others_paused_count", "vram_delta_mb", "before_mem", "after_mem")})
        entry = eng.session["stata"][0] if as_stata else next(e for e in eng.session["others"] if e["pid"] == proc.pid)
        assert entry["pid"] == proc.pid, "target entry mismatch"
        print(f"entry ws {entry['ws_before']:.1f} -> {entry['ws_after']:.1f} MB suspended={entry['suspended']} trimmed={entry['trimmed']} minimized_this_time={[w['minimized_this_time'] for w in entry['windows']]}")
        if as_stata:
            assert entry["suspended"] and entry["trimmed"], "stata not suspended/trimmed"
        else:
            assert entry["suspended"] and entry["trimmed"], "other not paused/trimmed in deep mode"
        assert entry["ws_after"] < entry["ws_before"] * 0.6, "working set not reduced enough"
        assert any(w["minimized_this_time"] for w in entry["windows"]), "window was not minimized"
        assert winmem.get_windows_for_pid(proc.pid)[0].minimized, "window not minimized in fact"

        # 心跳应停止（进程已挂起）
        time.sleep(0.5)
        snap = hb_val(hb)
        time.sleep(1.2)
        assert hb_val(hb) == snap, f"heartbeat still advancing while suspended: {snap} -> {hb_val(hb)}"
        print("heartbeat frozen while suspended OK:", snap)

        # 模拟应用崩溃后重新启动：应自动恢复
        eng = None  # 丢弃原对象，不调用 restore，状态只留在 state.json
        eng2 = engine.Engine()
        print("recovered on restart:", eng2.recovered)
        assert eng2.recovered["count"] >= 1 and eng2.recovered["failed"] == 0, "auto recovery failed"
        assert wait_hb_change(hb, snap, 3.0), "heartbeat did not resume after crash recovery"
        time.sleep(0.3)
        w_after = winmem.get_windows_for_pid(proc.pid)[0]
        assert not w_after.minimized, "window not restored after crash recovery"
        print("window restored after crash recovery OK, ws now:", round(winmem.get_process_working_set(proc.pid, p.create_time())), "MB")

        # 再走一次正常的 启动 -> 恢复 流程
        rep = eng2.start(deep_pause=not as_stata)
        entry = eng2.session["stata"][0] if as_stata else next(e for e in eng2.session["others"] if e["pid"] == proc.pid)
        snap = hb_val(hb)
        time.sleep(0.8)
        assert hb_val(hb) == snap, "heartbeat advancing after second suspend"
        r = eng2.restore()
        print("restore report:", {k: r[k] for k in ("resumed_count", "stata_resumed", "other_resumed", "failed_count", "windows_restored", "duration_sec")})
        assert r["ok"] and r["resumed_count"] >= 1 and r["failed_count"] == 0
        assert not engine.STATE_FILE.exists(), "state file not cleared after restore"
        assert wait_hb_change(hb, snap, 3.0), "heartbeat did not resume after restore"
        time.sleep(0.3)
        w_after = winmem.get_windows_for_pid(proc.pid)[0]
        assert not w_after.minimized, "window not restored after normal restore"
        ws_now = winmem.get_process_working_set(proc.pid, p.create_time())
        print(f"after restore: heartbeat OK, window visible, ws={ws_now:.0f}MB (was trimmed to {entry['ws_after']:.0f}MB)")
        return True
    finally:
        if eng is not None and eng.active:
            try:
                print("finally restore:", eng.restore())
            except Exception as exc:
                print("finally restore failed:", exc)
        if engine.STATE_FILE.exists():
            try:
                engine.Engine().restore()
            except Exception as exc:
                print("state cleanup failed:", exc)
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        os.environ["SGB_EXTRA_STATA_PIDS"] = ""
        os.environ["SGB_EXTRA_APP_PIDS"] = ""


def run_local_ai_tests():
    """深度模式：暂卸本地 AI 模型、恢复时重载、崩溃补救、正忙/失败分支。"""
    from fake_localai import FakeLocalAI, SMALL

    print("\n===== local ai (deep mode) =====")
    fake_dir = HERE / "_test_strata_fake"
    shutil.rmtree(fake_dir, ignore_errors=True)
    fake = FakeLocalAI(loaded=True, small_loaded=[SMALL], load_delay=0.4, unload_delay=0.1).start()
    fake.install_env(fake_dir)
    hb = HERE / "hb_ai.txt"
    os.environ["SGB_EXTRA_APP_PIDS"] = ""
    proc = spawn(hb, "Stata/MP 18.0 - 本地AI测试")
    os.environ["SGB_EXTRA_STATA_PIDS"] = str(proc.pid)
    eng = None
    try:
        # 1) 普通模式：不碰本地 AI
        eng = engine.Engine()
        pre = eng.precheck()
        assert pre["local_ai"]["big_loaded"] is True, f"precheck local_ai wrong: {pre['local_ai']}"
        assert pre["local_ai"]["small_loaded"] == [SMALL], f"small not detected: {pre['local_ai']}"
        rep = eng.start(deep_pause=False)
        assert rep.get("local_ai") is None, "normal mode should not touch local ai"
        assert fake.state["loaded"] is True and fake.state["unload_calls"] == 0
        eng.restore()
        eng = None
        print("normal mode leaves local ai alone OK")

        # 2) 深度模式：卸载 → 恢复时重载
        eng = engine.Engine()
        t0 = time.time()
        rep = eng.start(deep_pause=True)
        lai = rep.get("local_ai") or {}
        print(f"deep start local_ai: {lai} ({time.time() - t0:.1f}s)")
        assert lai.get("big") and lai["big"][0]["ok"] is True, f"big model not unloaded: {lai}"
        assert lai.get("small") and lai["small"][0]["ok"] is True, f"small model not unloaded: {lai}"
        assert fake.state["loaded"] is False, "fake strata still loaded"
        assert fake.state["small_loaded"] == [], "fake ollama still loaded"
        sess_ai = (eng.session or {}).get("local_ai") or {}
        assert engine.localai.pending(sess_ai), "session not marked pending reload"
        stored = engine.STATE_FILE.read_text(encoding="utf-8")
        assert "local_ai" in stored, "state file missing local_ai"
        assert fake.key not in stored, "api_key leaked into state file"
        t1 = time.time()
        r = eng.restore()
        print(f"restore ai_reload: {r.get('ai_reload')} ({time.time() - t1:.1f}s)")
        assert r.get("ai_reload") and r["ai_reload"]["ok"] is True, "model not reloaded on restore"
        assert fake.state["loaded"] is True and fake.state["small_loaded"] == [SMALL]
        assert not engine.STATE_FILE.exists(), "state file not cleared after restore"
        eng = None
        print("deep start unloads + restore reloads OK")

        # 3) 崩溃补救：深度模式开始后引擎直接消失，新引擎应在后台重载模型
        eng = engine.Engine()
        eng.start(deep_pause=True)
        assert fake.state["loaded"] is False
        eng = None
        eng2 = engine.Engine()
        print("recovered:", eng2.recovered, "ai_recovering:", eng2.ai_recovering)
        end = time.time() + 8
        while time.time() < end and fake.state["loaded"] is False:
            time.sleep(0.1)
        time.sleep(0.4)
        assert fake.state["loaded"] is True, "crash recovery did not reload local ai"
        assert not engine.STATE_FILE.exists(), "state not cleared after bg reload"
        print("crash recovery reloads local ai in background OK")
        eng2.restore()
        eng2 = None

        # 4) 模型正忙（409 busy）：重试后成功
        fake.state["loaded"] = True
        fake.state["busy_unload"] = 1
        before_unload = fake.state["unload_calls"]
        eng = engine.Engine()
        eng.start(deep_pause=True)
        assert fake.state["loaded"] is False, "busy unload should retry and succeed"
        assert fake.state["unload_calls"] == before_unload + 2, f"unload retry count wrong: {fake.state['unload_calls']}"
        eng.restore()
        eng = None
        print("busy(409) unload retried OK")

        # 5) 一直忙：如实报告 busy，不阻塞开始，恢复时也不乱重载
        fake.state["loaded"] = True
        fake.state["busy_unload"] = 9
        loads_before = fake.state["load_calls"]
        eng = engine.Engine()
        rep = eng.start(deep_pause=True)
        lai = rep.get("local_ai") or {}
        assert lai.get("big") and lai["big"][0]["ok"] is False and lai["big"][0].get("error") == "busy", f"busy not reported: {lai}"
        r = eng.restore()
        rel = r.get("ai_reload") or {}
        assert rel.get("big") == [], f"busy big model should not be reloaded on restore: {rel}"
        assert fake.state["load_calls"] == loads_before, "unexpected /v1/load call for busy model"
        eng = None
        fake.state["busy_unload"] = 0
        fake.state["loaded"] = True
        print("persistent busy reported OK")

        # 6) 重载失败（重试一次后仍失败）：恢复仍完成，并如实报告 ai_reload.ok=False
        eng = engine.Engine()
        rep = eng.start(deep_pause=True)
        assert fake.state["loaded"] is False
        fake.state["fail_load"] = 2
        r = eng.restore()
        print("reload failed report:", r.get("ai_reload"), "failed_count:", r.get("failed_count"))
        assert r.get("failed_count") == 0 and r["ai_reload"]["ok"] is False, f"reload failure not reported: {r.get('ai_reload')}"
        assert r["ai_reload"]["big"][0].get("error"), "reload error message missing"
        eng = None
        fake.state["fail_load"] = 0
        fake.state["loaded"] = True
        print("reload failure reported OK")
        return True
    finally:
        if eng is not None and eng.active:
            try:
                eng.restore()
            except Exception as exc:
                print("finally restore failed:", exc)
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        os.environ["SGB_EXTRA_STATA_PIDS"] = ""
        os.environ["SGB_STRATA_DIR"] = str(_STRATA_ISO)
        os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"
        fake.stop()


if __name__ == "__main__":
    ok1 = run_scenario("stata", as_stata=True)
    ok2 = run_scenario("other", as_stata=False)
    ok3 = run_local_ai_tests()
    print("\nALL ENGINE TESTS PASSED" if ok1 and ok2 and ok3 else "FAILED")
