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
import localai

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
        fake.state["busy_unload"] = 999
        loads_before = fake.state["load_calls"]
        old_wait = localai.BUSY_WAIT_UNLOAD
        localai.BUSY_WAIT_UNLOAD = 0.15  # 测试里缩短等待窗口，避免拖慢用例
        try:
            eng = engine.Engine()
            rep = eng.start(deep_pause=True)
            lai = rep.get("local_ai") or {}
            assert lai.get("big") and lai["big"][0]["ok"] is False and lai["big"][0].get("error") == "busy", f"busy not reported: {lai}"
            r = eng.restore()
            rel = r.get("ai_reload") or {}
            assert rel.get("big") == [], f"busy big model should not be reloaded on restore: {rel}"
            assert fake.state["load_calls"] == loads_before, "unexpected /v1/load call for busy model"
            eng = None
        finally:
            localai.BUSY_WAIT_UNLOAD = old_wait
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


def run_ai_only_tests():
    """AI 让路模式：只暂卸本地 AI 模型并挂起其他本地 AI 进程；Stata 与其他软件完全不动。"""
    from fake_localai import FakeLocalAI, SMALL

    print("\n===== ai-only mode =====")
    # 识别规则（纯函数）：覆盖本机常见的本地大模型软件，且不误伤普通程序
    cases = [
        ("strata.exe", "", None, "strata"),
        ("strata-desktop.exe", "", None, "strata"),
        ("python.exe", r"C:\Users\x\AppData\Local\Programs\Strata\control\python\python.exe", None, "strata"),
        ("ollama.exe", "", None, "ollama"),
        ("ollama app.exe", "", None, "ollama"),
        ("LM Studio.exe", "", None, "other"),
        ("llama-server.exe", "", None, "other"),
        ("koboldcpp.exe", "", None, "other"),
        ("vllm.exe", "", None, "other"),
        ("python.exe", r"C:\Python312\python.exe", "-m vllm.entrypoints.openai.api_server", "other"),
        ("python.exe", r"C:\Python312\python.exe", "main.py --listen  # comfyui", "other"),
        ("chrome.exe", r"C:\Chrome\chrome.exe", "", None),
        ("python.exe", r"C:\Python312\python.exe", "C:\\work\\tests\\ui_harness.py", None),
        ("node.exe", r"C:\Program Files\nodejs\node.exe", "workbuddy-app", None),
        ("explorer.exe", r"C:\Windows\explorer.exe", "", None),
    ]
    for name, exe, cmd, want in cases:
        got = engine.ai_proc_kind(name, exe, cmd or "")
        assert got == want, f"ai_proc_kind({name!r}, {exe!r}, {cmd!r}) = {got!r}, want {want!r}"
    print("ai_proc_kind classification OK")

    fake_dir = HERE / "_test_strata_fake"
    shutil.rmtree(fake_dir, ignore_errors=True)
    fake = FakeLocalAI(loaded=True, small_loaded=[SMALL], load_delay=0.4, unload_delay=0.1).start()
    fake.install_env(fake_dir)
    hb_stata = HERE / "hb_ai_stata.txt"
    hb_other = HERE / "hb_ai_other.txt"
    hb_ai = HERE / "hb_ai_proc.txt"
    os.environ["SGB_EXTRA_APP_PIDS"] = ""
    stata_p = spawn(hb_stata, "Stata/MP 18.0 - AI让路测试")
    other_p = spawn(hb_other, "Chrome - AI让路测试后台")
    ai_p = spawn(hb_ai, "LM Studio - AI让路测试本地AI")
    os.environ["SGB_EXTRA_STATA_PIDS"] = str(stata_p.pid)
    os.environ["SGB_EXTRA_APP_PIDS"] = str(other_p.pid)
    # 测试隔离：只把这个 dummy 当作本机唯一“其他本地 AI 进程”，不碰真实 Strata / Ollama 进程
    os.environ["SGB_AI_PIDS"] = str(ai_p.pid)
    eng = None
    try:
        # 0) 标准模式不碰本地 AI 进程
        eng = engine.Engine()
        rep0 = eng.start(deep_pause=False)
        assert eng.session.get("ai_procs") == [], "standard mode should not hold AI processes"
        s0 = hb_ai.read_text(encoding="utf-8").strip()
        time.sleep(0.7)
        assert hb_ai.read_text(encoding="utf-8").strip() != s0, "AI proc should keep running in standard mode"
        eng.restore()
        eng = None
        print("standard mode leaves local AI processes alone OK")

        # 1) AI 让路：模型卸载 + AI 进程挂起；Stata 与普通后台照常运行
        pre = engine.Engine().precheck()
        mine = [p for p in pre.get("ai_procs") or [] if p["pid"] == ai_p.pid]
        assert mine and mine[0]["kind"] == "other" and mine[0]["suspend"] is True, f"AI proc not discovered: {mine}"
        assert not any(p["pid"] == stata_p.pid for p in pre["ai_procs"]), "Stata treated as local AI"
        assert not any(p["pid"] == other_p.pid for p in pre["ai_procs"]), "normal app treated as local AI"

        eng = engine.Engine()
        t0 = time.time()
        stata_snap = hb_stata.read_text(encoding="utf-8").strip()
        other_snap = hb_other.read_text(encoding="utf-8").strip()
        rep = eng.start(mode=engine.MODE_AI)
        print(
            f"ai-only start: mode={rep.get('mode')} ai_procs={rep.get('ai_procs_count')} "
            f"paused={rep.get('ai_procs_paused_count')} ws={rep.get('ai_procs_saved_mb')} "
            f"vram_delta={rep.get('vram_delta_mb')} ({time.time() - t0:.1f}s)"
        )
        assert rep["mode"] == engine.MODE_AI and rep["deep_pause"] is False
        lai = rep.get("local_ai") or {}
        assert lai.get("big") and lai["big"][0]["ok"] is True, f"big model not unloaded: {lai}"
        assert lai.get("small") and lai["small"][0]["ok"] is True, f"small model not unloaded: {lai}"
        assert fake.state["loaded"] is False and fake.state["small_loaded"] == []
        assert rep["stata_count"] == 0 and rep["others_count"] == 0
        assert rep["all_procs_trimmed_count"] == 0, "ai-only must not trim all processes"
        assert rep.get("system_cleanup") == {}, "ai-only must not run system-wide cleanup"
        assert rep["ai_procs_count"] >= 1 and rep["ai_procs_paused_count"] >= 1
        sess_ai = next(e for e in eng.session["ai_procs"] if e["pid"] == ai_p.pid)
        assert sess_ai["suspended"] and sess_ai["trimmed"], "injected AI proc not suspended/trimmed"
        assert sess_ai["ws_after"] < sess_ai["ws_before"], "AI proc working set not reduced"
        a_snap = hb_ai.read_text(encoding="utf-8").strip()
        time.sleep(0.9)
        assert hb_ai.read_text(encoding="utf-8").strip() == a_snap, "AI proc heartbeat still advancing while suspended"
        # Stata 与普通后台未被冻结：心跳继续、窗口未最小化
        time.sleep(0.8)
        assert hb_stata.read_text(encoding="utf-8").strip() != stata_snap, "Stata was frozen in ai-only mode"
        assert hb_other.read_text(encoding="utf-8").strip() != other_snap, "normal app was frozen in ai-only mode"
        assert not any(w.minimized for w in winmem.get_windows_for_pid(stata_p.pid)), "Stata window minimized in ai-only mode"
        assert not any(w.minimized for w in winmem.get_windows_for_pid(other_p.pid)), "normal app window minimized in ai-only mode"
        stored = engine.STATE_FILE.read_text(encoding="utf-8")
        assert "ai_procs" in stored and fake.key not in stored and "\"mode\": \"ai_only\"" in stored
        print("ai-only: Stata & normal app untouched OK; AI proc suspended OK")

        r = eng.restore()
        print("ai-only restore:", {k: r.get(k) for k in ("resumed_count", "ai_resumed", "failed_count")}, "ai_reload:", r.get("ai_reload"))
        assert r["ok"] and r["failed_count"] == 0
        assert r["ai_resumed"] >= 1, f"AI proc not resumed: {r}"
        assert r.get("ai_reload") and r["ai_reload"]["ok"] is True
        assert fake.state["loaded"] is True and fake.state["small_loaded"] == [SMALL]
        assert not engine.STATE_FILE.exists(), "state file not cleared after restore"
        a_after = hb_ai.read_text(encoding="utf-8").strip()
        time.sleep(0.8)
        assert hb_ai.read_text(encoding="utf-8").strip() != a_after, "AI proc heartbeat not resumed after restore"
        eng = None
        print("ai-only start + restore OK")

        # 2) 崩溃补救：AI 让路后助手消失，新引擎应恢复 AI 进程并后台重载模型
        eng = engine.Engine()
        eng.start(mode=engine.MODE_AI)
        assert fake.state["loaded"] is False
        eng = None
        eng2 = engine.Engine()
        print("ai-only recovered:", eng2.recovered, "ai_recovering:", eng2.ai_recovering)
        assert eng2.recovered["count"] >= 1 and eng2.recovered["failed"] == 0, "AI proc not auto-resumed"
        end = time.time() + 8
        while time.time() < end and fake.state["loaded"] is False:
            time.sleep(0.1)
        time.sleep(0.4)
        assert fake.state["loaded"] is True, "crash recovery did not reload local ai"
        assert not engine.STATE_FILE.exists(), "state not cleared after bg reload"
        a_rec = hb_ai.read_text(encoding="utf-8").strip()
        time.sleep(0.8)
        assert hb_ai.read_text(encoding="utf-8").strip() != a_rec, "AI proc not running after crash recovery"
        eng2.restore()
        eng2 = None
        print("ai-only crash recovery OK")

        # 3) 没有任何本地 AI 时：AI 让路也能正常开始/恢复（不报错、不误重叠）
        fake.stop()
        fake = None
        os.environ["SGB_AI_PIDS"] = ""
        eng = engine.Engine()
        rep = eng.start(mode=engine.MODE_AI)
        assert rep["mode"] == engine.MODE_AI and rep["local_ai"] is None, f"empty ai-only unexpected: {rep.get('local_ai')}"
        assert rep["ai_procs_count"] == 0 and rep["stata_count"] == 0 and rep["others_count"] == 0
        r = eng.restore()
        assert r["ok"] and r["failed_count"] == 0 and r["resumed_count"] == 0
        eng = None
        print("ai-only with nothing to do OK")
        return True
    finally:
        if eng is not None and eng.active:
            try:
                eng.restore()
            except Exception as exc:
                print("finally restore failed:", exc)
        if engine.STATE_FILE.exists():
            try:
                engine.Engine().restore()
            except Exception as exc:
                print("state cleanup failed:", exc)
        for p in (stata_p, other_p, ai_p):
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        os.environ["SGB_EXTRA_STATA_PIDS"] = ""
        os.environ["SGB_EXTRA_APP_PIDS"] = ""
        os.environ.pop("SGB_AI_PIDS", None)
        os.environ["SGB_STRATA_DIR"] = str(_STRATA_ISO)
        os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"
        if fake is not None:
            fake.stop()


if __name__ == "__main__":
    ok1 = run_scenario("stata", as_stata=True)
    ok2 = run_scenario("other", as_stata=False)
    ok3 = run_local_ai_tests()
    ok4 = run_ai_only_tests()
    print("\nALL ENGINE TESTS PASSED" if ok1 and ok2 and ok3 and ok4 else "FAILED")
