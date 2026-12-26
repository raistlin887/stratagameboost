# -*- coding: utf-8 -*-
"""测试用模拟目标：占用约 150 MB 内存，有窗口，并持续写心跳以验证是否被挂起。"""
import os
import sys
import time
import tkinter as tk
from tkinter import ttk

HB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "dummy_heartbeat.txt")
TITLE = sys.argv[2] if len(sys.argv) > 2 else "Stata/MP 18.0 - 模拟目标"

# 触页，确保工作集真实占用
blob = bytearray(150 * 1024 * 1024)
for i in range(0, len(blob), 4096):
    blob[i] = (i // 4096) & 0xFF

root = tk.Tk()
root.title(TITLE)
root.geometry("460x220+80+80")
tk.Label(root, text="Stata 模拟目标（测试用）\n占用约 150 MB", font=("Microsoft YaHei UI", 13)).pack(pady=24)
var = tk.StringVar(value="心跳：未开始")
tk.Label(root, textvariable=var, font=("Consolas", 11)).pack()
count = 0


def tick():
    global count
    count += 1
    with open(HB, "w", encoding="utf-8") as f:
        f.write(f"{time.time():.3f} {count}\n")
    var.set(f"心跳：{count}")
    root.after(150, tick)


tick()
root.mainloop()
