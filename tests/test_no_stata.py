# -*- coding: utf-8 -*-
"""无 Stata 时的点击决策：本地 AI 占用显存时不应再拿“未检测到 Stata”拦人。"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
os.environ.setdefault("SGB_DATA_DIR", str(HERE / "_nostata_data"))
os.environ["SGB_STRATA_DIR"] = str(HERE / "_nostata_strata_empty")
os.environ["SGB_OLLAMA_BASE"] = "http://127.0.0.1:9"

import app as appmod  # noqa: E402


def pre(stata=False, big_loaded=None):
    big = [] if big_loaded is None else [{"port": 18501, "model": "qwen4-35b-a3b-compact", "loaded": big_loaded}]
    return {"stata": [{"pid": 1}] if stata else [], "local_ai": {"big": big, "small_loaded": []}}


f = appmod.no_stata_prompt
# ---- Stata 进程名识别：绝不能把本助手自己当成 Stata ----
import engine  # noqa: E402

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

# 有 Stata：直接开始
assert f(pre(stata=True, big_loaded=True), deep=False) is None
assert f(pre(stata=True, big_loaded=True), deep=True) is None
# 无 Stata + 深度模式 + 本地 AI 占用：不弹窗，直接开始
assert f(pre(big_loaded=True), deep=True) is None
# 无 Stata + 未开深度：要确认，并说明本次不会释放显存
m = f(pre(big_loaded=True), deep=False)
assert m and "深度模式没有开启" in m and "显存" in m, m
# 无 Stata + 深度模式但本地 AI 未加载：要确认
m = f(pre(big_loaded=False), deep=True)
assert m and "本地 AI 模型也没有占用显存" in m and "深度模式" in m, m
# 无 Stata + 未开深度 + 无本地 AI：保持原确认文案
m = f(pre(), deep=False)
assert m and "仍要清理其他后台程序并进入游戏模式吗" in m, m
# 边界：pre 为 None、local_ai 缺失
assert f(None, deep=False) is not None
assert f({"stata": []}, deep=True) is not None
print("NO-STATA PROMPT TESTS PASSED")
