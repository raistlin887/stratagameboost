# -*- coding: utf-8 -*-
"""点击决策与三档模式配置：无 Stata 时不应再拿“未检测到 Stata”拦人；AI 让路模式规则独立。"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
os.environ.setdefault("SGB_DATA_DIR", str(HERE / "_nostata_data"))
os.environ["SGB_STRATA_DIR"] = str(HERE / "_nostata_strata_empty")
os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"

import app as appmod  # noqa: E402
import engine  # noqa: E402


def pre(stata=False, big_loaded=None, small=None, ai_procs=None):
    big = [] if big_loaded is None else [{"port": 18501, "model": "qwen4-35b-a3b-compact", "loaded": big_loaded}]
    return {
        "stata": [{"pid": 1}] if stata else [],
        "local_ai": {"big": big, "small_loaded": small or []},
        "ai_procs": ai_procs or [],
    }


f = appmod.no_stata_prompt

# ---- Stata 进程名识别：绝不能把本助手自己当成 Stata ----
for own in ("StataGameBoost.exe", "StataGameBoostTest.exe", "statagameboost.exe", "StataGameBoost",
            "StrataGameBoost.exe", "StrataGameBoostTest.exe", "stratagameboost.exe", "StrataGameBoost"):
    assert not engine.is_stata_name(own), f"own exe misdetected as Stata: {own}"
assert engine.is_excluded_app("StrataGameBoostTest.exe", r"I:\x\StrataGameBoostTest.exe")
assert engine.is_excluded_app("StataGameBoostTest.exe", r"I:\x\StataGameBoostTest.exe")
for real in ("StataMP-64.exe", "StataSE-64.exe", "StataBE-64.exe", "StataIC-64.exe",
             "StataMP.exe", "StataSE.exe", "StataIC.exe", "Stata.exe", "stata-mp", "stata-mp-64",
             "StataNowMP-64.exe", "StataNowSE-64.exe", "stata-64.exe", "StataNow.exe"):
    assert engine.is_stata_name(real), f"real Stata exe not detected: {real}"
for other in ("StataGameBoost.exe", "StrataGameBoost.exe", "Strata.exe", "strata-desktop.exe", "StataViewer.exe", "notstata.exe", "Stata18x.exe"):
    assert not engine.is_stata_name(other), f"non-Stata misdetected: {other}"
print("STATA NAME MATCH TESTS PASSED")

# ---- 标准 / 深度模式（旧行为） ----
# 有 Stata：直接开始
assert f(pre(stata=True, big_loaded=True), deep=False) is None
assert f(pre(stata=True, big_loaded=True), deep=True) is None
# 无 Stata + 深度模式 + 本地 AI 占用：不弹窗，直接开始
assert f(pre(big_loaded=True), deep=True) is None
# 无 Stata + 未开深度：要确认，并说明本次不会暂卸；不能再说“没有检测到正在运行的 Stata”
m = f(pre(big_loaded=True), deep=False)
assert m and "不会暂卸" in m and "AI 让路" in m and "显存" in m, m
assert "检测到 Strata 本地 AI 正在运行" in m and "没有检测到正在运行的 Stata" not in m, m
# 无 Stata + 标准 + 只有本地 AI 进程（模型未加载）：确认文案提到本地 AI 正在运行
m = f(pre(ai_procs=[{"pid": 9, "display": "LM Studio", "kind": "other"}]), deep=False)
assert m and "本地 AI 正在运行" in m and "模型尚未加载" in m, m
# 无 Stata + 深度模式但本地 AI 未加载：要确认
m = f(pre(big_loaded=False), deep=True)
assert m and "本地 AI 模型也没有占用显存" in m and "深度模式" in m, m
# 无 Stata + 未开深度 + 无本地 AI：保持原确认文案
m = f(pre(), deep=False)
assert m and "仍要清理其他后台程序并进入标准模式吗" in m, m
# 边界：pre 为 None、local_ai 缺失
assert f(None, deep=False) is not None
assert f({"stata": []}, deep=True) is not None
print("NO-STATA PROMPT TESTS PASSED")

# ---- 确认框标题：本地 AI 在跑时不再误写“未检测到 Stata” ----
T = appmod.no_stata_prompt_title
assert T(pre(big_loaded=True), mode=engine.MODE_STANDARD) == "当前为标准模式"
assert T(pre(big_loaded=True), mode=engine.MODE_DEEP) == "确认"
assert T(pre(big_loaded=False), mode=engine.MODE_DEEP) == "本地 AI 模型未加载"
assert T(pre(), mode=engine.MODE_DEEP) == "未检测到 Stata"
assert T(pre(ai_procs=[{"pid": 9, "kind": "strata"}]), mode=engine.MODE_STANDARD) == "当前为标准模式"
assert T(pre(), mode=engine.MODE_STANDARD) == "未检测到 Stata"
assert T(pre(stata=True), mode=engine.MODE_STANDARD) == "确认"
assert T(pre(big_loaded=False), mode=engine.MODE_AI) == "未检测到本地 AI"
assert T(None, mode=engine.MODE_STANDARD) == "未检测到 Stata"
print("PROMPT TITLE TESTS PASSED")

# ---- 本地 AI 运行状态摘要 ----
S = engine.strata_ai_summary
s = S(pre(big_loaded=True))
assert s["strata_running"] and s["strata_loaded"] and s["any_ai_running"] and s["model"] == "qwen4-35b-a3b-compact", s
s = S(pre(ai_procs=[{"pid": 1, "kind": "strata"}]))
assert s["strata_running"] and not s["strata_loaded"] and s["any_ai_running"], s
s = S(pre(small=["qwen3.5:4b"]))
assert s["ollama_running"] and not s["strata_running"] and s["any_ai_running"], s
s = S(pre(ai_procs=[{"pid": 2, "kind": "other"}]))
assert s["other_ai_count"] == 1 and s["any_ai_running"] and not s["strata_running"], s
s = S(None)
assert not s["any_ai_running"] and not s["strata_running"] and not s["strata_loaded"], s
print("AI SUMMARY TESTS PASSED")

# ---- AI 让路模式：不关心 Stata，只关心本地 AI ----
MODE_AI = engine.MODE_AI
# 本地 AI（Strata 大模型）加载中 → 直接开始，即使 Stata 也在运行或不在运行
assert f(pre(stata=True, big_loaded=True), mode=MODE_AI) is None
assert f(pre(big_loaded=True), mode=MODE_AI) is None
# 只有 Ollama 小模型 → 直接开始
assert f(pre(small=["qwen3.5:4b"]), mode=MODE_AI) is None
# 只有“其他本地大模型进程”（LM Studio 等）→ 直接开始
assert f(pre(ai_procs=[{"pid": 9, "display": "LM Studio", "kind": "other"}]), mode=MODE_AI) is None
# 什么本地 AI 都没有（即使开着一堆别的软件或 Stata）→ 要确认，并说明不会释放显存
m = f(pre(stata=True, big_loaded=False), mode=MODE_AI)
assert m and "AI 让路" in m and "不会释放显存" in m, m
print("AI-ONLY PROMPT TESTS PASSED")

# ---- 三档模式配置：读写、旧 deep_pause 兼容 ----
cfg_dir = HERE / "_nostata_data"
cfg_file = engine.CONFIG_FILE
try:
    for mode in (engine.MODE_STANDARD, engine.MODE_AI, engine.MODE_DEEP):
        engine.save_config({"mode": mode})
        got = engine.load_config()
        assert got["mode"] == mode and got["deep_pause"] == (mode == engine.MODE_DEEP), f"mode roundtrip failed: {mode} -> {got}"
    # 旧版本配置只有 deep_pause 布尔值：true -> 深度，false -> 标准
    engine._atomic_write_json(cfg_file, {"deep_pause": True})
    assert engine.load_config()["mode"] == engine.MODE_DEEP
    engine._atomic_write_json(cfg_file, {"deep_pause": False})
    assert engine.load_config()["mode"] == engine.MODE_STANDARD
    # 未知模式回落到标准
    engine._atomic_write_json(cfg_file, {"mode": "bogus"})
    assert engine.load_config()["mode"] == engine.MODE_STANDARD
    print("MODE CONFIG TESTS PASSED")
finally:
    try:
        cfg_file.unlink()
    except OSError:
        pass
