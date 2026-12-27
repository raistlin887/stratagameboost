# -*- coding: utf-8 -*-
"""Strata 让路助手 —— 桌面界面、托盘与全局热键。"""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image, ImageDraw
import pystray

import engine
import winmem
from engine import Engine, fmt_duration, fmt_mb, log

APP_TITLE = "Strata 让路助手"

# ----------------------------------------------------------------------------
# 配色
# ----------------------------------------------------------------------------
C_BG = "#070D19"
C_CARD = "#0E192B"
C_CARD_HERO = "#0C1A2E"
C_CARD_OPT = "#0B1424"
C_BORDER = "#1B2C47"
C_BORDER_HERO = "#1E3A5F"
C_TEXT = "#F1F5F9"
C_TEXT_SOFT = "#C7D4E6"
C_MUTED = "#8798B2"
C_DIM = "#5F718B"
C_TRACK = "#1B2B45"
C_ACCENT = "#38BDF8"
C_ACCENT_HOVER = "#0EA5E9"
C_BLUE_BTN = "#2563EB"
C_BLUE_BTN_HOVER = "#1D4ED8"
C_GREEN = "#34D399"
C_GREEN_BRIGHT = "#5EEAD4"
C_GREEN_BTN = "#0F9F78"
C_GREEN_BTN_HOVER = "#0B8563"
C_AMBER = "#FBBF24"
C_RED = "#F87171"
C_PURPLE = "#A78BFA"

F_CN = "Microsoft YaHei UI"
F_NUM = "Segoe UI"

# 三档模式：界面上用中文标签，内部用 engine 的 mode 常量
MODE_LABELS = {
    engine.MODE_STANDARD: "标准",
    engine.MODE_AI: "AI 让路",
    engine.MODE_DEEP: "深度",
}
LABEL_MODES = {v: k for k, v in MODE_LABELS.items()}
MODE_VALUES_UI = [MODE_LABELS[engine.MODE_STANDARD], MODE_LABELS[engine.MODE_AI], MODE_LABELS[engine.MODE_DEEP]]


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), rel)


def rounded_icon(size: int) -> Image.Image:
    path = resource_path(os.path.join("assets", "app.png"))
    try:
        return Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
    except Exception:
        img = Image.new("RGBA", (size, size), (14, 165, 233, 255))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 4, fill=(14, 165, 233, 255))
        return img


def no_stata_prompt(pre: dict | None, deep: bool | None = None, mode: str | None = None) -> str | None:
    """未检测到 Stata 时点击按钮的决策。

    - AI 让路模式：不关心 Stata；检测到本地 AI 模型或本地 AI 进程就直接开始，
      什么都没检测到时返回确认框正文（说明本次不会释放显存）。
    - 检测到 Stata：返回 None（直接开始）。
    - 深度模式开启且本地 AI 模型正在占用显存：本地 AI 本身就是本次要释放的目标，
      返回 None（直接开始，不再弹“未检测到 Stata”打断）。
    - 其余情况返回确认框正文（字符串），由调用方弹窗确认。
    """
    pre = pre or {}
    if mode is None:
        mode = engine.MODE_DEEP if deep else engine.MODE_STANDARD
    deep = (mode == engine.MODE_DEEP)
    ai_big = (pre.get("local_ai") or {}).get("big") or []
    ai_loaded = any(i.get("loaded") for i in ai_big)
    ai_small = (pre.get("local_ai") or {}).get("small_loaded") or []
    ai_procs = pre.get("ai_procs") or []
    if mode == engine.MODE_AI:
        if ai_loaded or ai_small or ai_procs:
            return None
        return (
            "当前没有检测到正在运行的本地 AI 模型或本地 AI 进程。\n\n"
            "AI 让路模式只会暂卸本地大模型、挂起其他本地 AI 进程，不冻结 Stata 和别的软件；"
            "现在点下去不会释放显存。\n\n仍要进入 AI 让路模式吗？（想释放显存请先打开 Strata、Ollama 等本地 AI）"
        )
    if pre.get("stata"):
        return None
    if deep and ai_loaded:
        return None
    ai = engine.strata_ai_summary(pre)
    if ai_loaded:
        return (
            "检测到 Strata 本地 AI 正在运行（模型已加载，占用约 6GB 显存），"
            "当前没有检测到 Stata 统计软件。\n\n"
            "当前是标准模式：只回收内存，不会暂卸本地 AI 模型。\n\n"
            "仍要清理其他后台程序的内存吗？（想释放显存请把下方切换到“AI 让路”）"
        )
    if deep:
        return (
            "当前没有检测到 Stata 统计软件，本地 AI 模型也没有占用显存。\n\n"
            "仍要回收其他后台程序内存并进入深度模式吗？"
        )
    if ai["any_ai_running"]:
        return (
            "当前没有检测到 Stata 统计软件；检测到本地 AI 正在运行（模型尚未加载）。\n\n"
            "仍要清理其他后台程序并进入标准模式吗？"
        )
    return "当前没有检测到 Stata 统计软件。\n\n仍要清理其他后台程序并进入标准模式吗？"


def no_stata_prompt_title(pre: dict | None, mode: str | None = None) -> str:
    """配合 no_stata_prompt 的确认框标题：本地 AI 在运行时不再误写“未检测到 Stata”。"""
    pre = pre or {}
    if mode == engine.MODE_AI:
        return "未检测到本地 AI"
    if pre.get("stata"):
        return "确认"
    ai = engine.strata_ai_summary(pre)
    if ai["any_ai_running"]:
        if (mode or engine.MODE_STANDARD) == engine.MODE_STANDARD:
            return "当前为标准模式"
        return "确认" if ai["strata_loaded"] else "本地 AI 模型未加载"
    return "未检测到 Stata"


class StrataBoostApp:
    def __init__(self, root: ctk.CTk) -> None:
        self.root = root
        self.engine = Engine()
        self.cfg = engine.load_config()
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self.busy_kind: str | None = None
        self.quitting = False
        self.active = self.engine.active
        self.active_started_at: float | None = None
        self.report: dict | None = self.engine.report
        self.last_restore: dict | None = None
        self.show_last_restore = False
        self.recovered_notice = 0
        self.metrics: dict | None = None
        self.vram: dict | None = None
        self.pre: dict | None = None
        self.tray_icon = None
        self.tray_ok = False
        self.tray_hint_shown = False
        self.hotkey_down = False
        self._stop_monitor = False
        self._wake = threading.Event()
        self._topmost_job = None
        self._hide_job = None
        self._elapsed_job = None

        if self.engine.recovered.get("count", 0) > 0 and not self.active:
            self.recovered_notice = self.engine.recovered["count"]
        if self.active:
            sess = self.engine.session or {}
            self.active_started_at = float(sess.get("started_at") or time.time())
            self.report = sess.get("report") or self.report
        else:
            try:
                self.pre = self.engine.precheck()
            except Exception as exc:
                log(f"initial precheck failed: {exc}")

        self._build_ui()
        self._apply_state_to_ui()
        self._setup_tray()
        self._start_monitor()
        self.root.after(80, self._drain_queue)
        self.root.after(70, self._poll_hotkey)
        self.root.after(500, self._tick_elapsed)
        self._wake.set()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.root.title(APP_TITLE)
        self.root.configure(fg_color=C_BG)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.root.iconbitmap(resource_path(os.path.join("assets", "app.ico")))
        except Exception:
            pass

        width, height = 464, 686
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2 - 24)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

        outer = ctk.CTkFrame(self.root, fg_color=C_BG, corner_radius=0)
        outer.pack(fill="both", expand=True)
        body = ctk.CTkFrame(outer, fg_color=C_BG, corner_radius=0)
        body.pack(fill="both", expand=True, padx=22, pady=(16, 10))

        # ---------- 顶栏 ----------
        header = ctk.CTkFrame(body, fg_color=C_BG, height=44)
        header.pack(fill="x", pady=(0, 12))
        header.pack_propagate(False)
        self._icon_img = ctk.CTkImage(light_image=rounded_icon(84), dark_image=rounded_icon(84), size=(42, 42))
        ctk.CTkLabel(header, text="", image=self._icon_img, width=42, height=42).pack(side="left", padx=(0, 10))
        title_box = ctk.CTkFrame(header, fg_color=C_BG)
        title_box.pack(side="left", fill="y")
        ctk.CTkLabel(
            title_box, text=APP_TITLE, font=ctk.CTkFont(family=F_CN, size=19, weight="bold"),
            text_color=C_TEXT, anchor="w", height=24,
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box, text="游戏前腾内存，结束后一键恢复", font=ctk.CTkFont(family=F_CN, size=11),
            text_color=C_MUTED, anchor="w", height=16,
        ).pack(anchor="w", pady=(1, 0))
        self.status_pill = ctk.CTkLabel(
            header, text="待机中", font=ctk.CTkFont(family=F_CN, size=12, weight="bold"),
            text_color=C_ACCENT, fg_color="#0E2438", corner_radius=13, width=82, height=27,
        )
        self.status_pill.pack(side="right", pady=8)

        # ---------- 内存 / 显存 卡片 ----------
        metrics_row = ctk.CTkFrame(body, fg_color=C_BG)
        metrics_row.pack(fill="x")
        metrics_row.grid_columnconfigure(0, weight=1, uniform="metric")
        metrics_row.grid_columnconfigure(1, weight=1, uniform="metric")

        ram_card = ctk.CTkFrame(
            metrics_row, fg_color=C_CARD, corner_radius=16, border_width=1, border_color=C_BORDER,
        )
        ram_card.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        top = ctk.CTkFrame(ram_card, fg_color=C_CARD, height=18)
        top.pack(fill="x", padx=14, pady=(10, 0))
        ctk.CTkLabel(top, text="内存可用", font=ctk.CTkFont(family=F_CN, size=12), text_color=C_MUTED, height=18).pack(side="left")
        self.ram_pct = ctk.CTkLabel(top, text="", font=ctk.CTkFont(family=F_CN, size=11), text_color=C_DIM, height=18)
        self.ram_pct.pack(side="right")
        self.ram_value = ctk.CTkLabel(
            ram_card, text="-- GB", font=ctk.CTkFont(family=F_NUM, size=26, weight="bold"),
            text_color=C_TEXT, anchor="w", height=34,
        )
        self.ram_value.pack(anchor="w", padx=14, pady=(3, 0))
        self.ram_bar = ctk.CTkProgressBar(ram_card, height=6, corner_radius=3, fg_color=C_TRACK, progress_color=C_ACCENT)
        self.ram_bar.pack(fill="x", padx=14, pady=(5, 0))
        self.ram_bar.set(0)
        self.ram_sub = ctk.CTkLabel(ram_card, text="共 -- GB", font=ctk.CTkFont(family=F_CN, size=10), text_color=C_DIM, anchor="w", height=14)
        self.ram_sub.pack(anchor="w", padx=14, pady=(5, 9))

        vram_card = ctk.CTkFrame(
            metrics_row, fg_color=C_CARD, corner_radius=16, border_width=1, border_color=C_BORDER,
        )
        vram_card.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        top2 = ctk.CTkFrame(vram_card, fg_color=C_CARD, height=18)
        top2.pack(fill="x", padx=14, pady=(10, 0))
        ctk.CTkLabel(top2, text="显存已用", font=ctk.CTkFont(family=F_CN, size=12), text_color=C_MUTED, height=18).pack(side="left")
        self.vram_pct = ctk.CTkLabel(top2, text="", font=ctk.CTkFont(family=F_CN, size=11), text_color=C_DIM, height=18)
        self.vram_pct.pack(side="right")
        self.vram_value = ctk.CTkLabel(
            vram_card, text="-- GB", font=ctk.CTkFont(family=F_NUM, size=26, weight="bold"),
            text_color=C_TEXT, anchor="w", height=34,
        )
        self.vram_value.pack(anchor="w", padx=14, pady=(3, 0))
        self.vram_bar = ctk.CTkProgressBar(vram_card, height=6, corner_radius=3, fg_color=C_TRACK, progress_color=C_PURPLE)
        self.vram_bar.pack(fill="x", padx=14, pady=(5, 0))
        self.vram_bar.set(0)
        self.vram_sub = ctk.CTkLabel(vram_card, text="NVIDIA 显卡", font=ctk.CTkFont(family=F_CN, size=10), text_color=C_DIM, anchor="w", height=14)
        self.vram_sub.pack(anchor="w", padx=14, pady=(5, 9))

        # ---------- 主信息卡 ----------
        self.hero = ctk.CTkFrame(body, fg_color=C_CARD_HERO, corner_radius=18, border_width=1, border_color=C_BORDER_HERO, height=214)
        self.hero.pack(fill="x", pady=(12, 0))
        self.hero.pack_propagate(False)

        # 待机内容（用内缩的普通 Frame 做容器，避免盖住 hero 的圆角）
        self.idle_body = tk.Frame(self.hero, bg=C_CARD_HERO, bd=0, highlightthickness=0)
        self.idle_body.place(x=8, y=8, relwidth=1, width=-16, relheight=1, height=-16)
        self.idle_kicker = ctk.CTkLabel(
            self.idle_body, text="准备就绪", font=ctk.CTkFont(family=F_CN, size=12, weight="bold"),
            text_color=C_ACCENT, anchor="w", height=18, fg_color=C_CARD_HERO,
        )
        self.idle_kicker.place(x=16, y=7)
        self.idle_title = ctk.CTkLabel(
            self.idle_body, text="正在读取系统状态…", font=ctk.CTkFont(family=F_CN, size=23, weight="bold"),
            text_color=C_TEXT, anchor="w", height=36, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.idle_title.place(x=16, y=28)
        self.idle_desc1 = ctk.CTkLabel(
            self.idle_body, text="", font=ctk.CTkFont(family=F_CN, size=12),
            text_color=C_TEXT_SOFT, anchor="w", height=20, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.idle_desc1.place(x=16, y=72)
        self.idle_desc2 = ctk.CTkLabel(
            self.idle_body, text="", font=ctk.CTkFont(family=F_CN, size=12),
            text_color=C_MUTED, anchor="w", height=20, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.idle_desc2.place(x=16, y=95)
        ctk.CTkFrame(self.idle_body, fg_color="#182A45", width=384, height=1, corner_radius=0).place(x=16, y=126)
        self.idle_hint = ctk.CTkLabel(
            self.idle_body, text="", font=ctk.CTkFont(family=F_CN, size=11),
            text_color=C_DIM, anchor="nw", height=54, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.idle_hint.place(x=16, y=136)

        # 游戏模式内容
        self.active_body = tk.Frame(self.hero, bg=C_CARD_HERO, bd=0, highlightthickness=0)
        self.active_body.place(x=8, y=8, relwidth=1, width=-16, relheight=1, height=-16)
        self.act_kicker = ctk.CTkLabel(
            self.active_body, text="游戏模式进行中", font=ctk.CTkFont(family=F_CN, size=12, weight="bold"),
            text_color=C_GREEN_BRIGHT, anchor="w", height=18, fg_color=C_CARD_HERO,
        )
        self.act_kicker.place(x=16, y=7)
        self.act_title = ctk.CTkLabel(
            self.active_body, text="已腾出 0 MB", font=ctk.CTkFont(family=F_NUM, size=31, weight="bold"),
            text_color=C_GREEN_BRIGHT, anchor="w", height=46, fg_color=C_CARD_HERO,
        )
        self.act_title.place(x=16, y=27)
        self.act_desc1 = ctk.CTkLabel(
            self.active_body, text="", font=ctk.CTkFont(family=F_CN, size=13),
            text_color="#DCE8F8", anchor="w", height=22, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.act_desc1.place(x=16, y=78)
        self.act_desc2 = ctk.CTkLabel(
            self.active_body, text="", font=ctk.CTkFont(family=F_CN, size=12),
            text_color="#AEBFD6", anchor="nw", height=40, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.act_desc2.place(x=16, y=101)
        self.act_vram = ctk.CTkLabel(
            self.active_body, text="", font=ctk.CTkFont(family=F_CN, size=11),
            text_color="#8FB8F5", anchor="w", height=18, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.act_vram.place(x=16, y=143)
        ctk.CTkFrame(self.active_body, fg_color="#182A45", width=384, height=1, corner_radius=0).place(x=16, y=166)
        self.act_tip = ctk.CTkLabel(
            self.active_body, text="按 Ctrl+Alt+G 或点下方按钮恢复；恢复后程序会按需加载内存。",
            font=ctk.CTkFont(family=F_CN, size=10), text_color=C_DIM, anchor="w", height=18, wraplength=384, justify="left", fg_color=C_CARD_HERO,
        )
        self.act_tip.place(x=16, y=175)

        # ---------- 主按钮 ----------
        self.main_btn = ctk.CTkButton(
            body, text="一键腾出内存", height=64, corner_radius=19,
            font=ctk.CTkFont(family=F_CN, size=21, weight="bold"),
            fg_color=C_BLUE_BTN, hover_color=C_BLUE_BTN_HOVER, text_color="#FFFFFF",
            command=lambda: self.on_toggle("ui"),
        )
        self.main_btn.pack(fill="x", pady=(13, 0))
        self.sub_label = ctk.CTkLabel(
            body, text="全局热键 Ctrl+Alt+G · 开始后自动缩到系统托盘", font=ctk.CTkFont(family=F_CN, size=11),
            text_color=C_DIM, height=16,
        )
        self.sub_label.pack(pady=(7, 0))

        # ---------- 模式选择：标准 / AI 让路 / 深度 ----------
        opt = ctk.CTkFrame(body, fg_color=C_CARD_OPT, corner_radius=16, border_width=1, border_color=C_BORDER)
        opt.pack(fill="x", pady=(11, 0))
        _cfg_mode = self.cfg.get("mode")
        if _cfg_mode not in MODE_LABELS:
            _cfg_mode = engine.MODE_DEEP if self.cfg.get("deep_pause") else engine.MODE_STANDARD
        self.mode_var = tk.StringVar(value=MODE_LABELS[_cfg_mode])
        self.mode_seg = ctk.CTkSegmentedButton(
            opt, values=MODE_VALUES_UI, variable=self.mode_var, command=self._on_mode_change,
            font=ctk.CTkFont(family=F_CN, size=13, weight="bold"),
            height=34, corner_radius=10,
            fg_color="#0E1B2E", selected_color=C_BLUE_BTN, selected_hover_color=C_BLUE_BTN_HOVER,
            unselected_color="#0E1B2E", unselected_hover_color="#17283F",
            text_color=C_TEXT, text_color_disabled=C_DIM,
        )
        self.mode_seg.pack(fill="x", padx=14, pady=(11, 2))
        self.opt_hint = ctk.CTkLabel(
            opt, text="", font=ctk.CTkFont(family=F_CN, size=11), text_color=C_MUTED,
            anchor="w", justify="left", wraplength=392, height=34,
        )
        self.opt_hint.pack(anchor="w", padx=14, pady=(0, 0))
        self.apps_preview = ctk.CTkLabel(
            opt, text="", font=ctk.CTkFont(family=F_CN, size=10), text_color="#7186A3",
            anchor="w", justify="left", wraplength=392, height=15,
        )
        self.apps_preview.pack(anchor="w", padx=14, pady=(2, 10))

        # ---------- 底部说明 ----------
        ctk.CTkLabel(
            body, text="只冻结，不关闭 · AI 让路只动本地模型 · 恢复时模型自动重载",
            font=ctk.CTkFont(family=F_CN, size=10), text_color=C_DIM, height=14,
        ).pack(pady=(9, 0))

    # ------------------------------------------------------------------
    # 状态与界面刷新
    # ------------------------------------------------------------------
    def _apply_state_to_ui(self) -> None:
        if self.active:
            self._render_active(self.report or {})
        else:
            self._render_idle()
        self._update_opt_texts()
        self._update_tray()

    def _current_mode(self) -> str:
        return LABEL_MODES.get(self.mode_var.get(), engine.MODE_STANDARD)

    def _update_opt_texts(self) -> None:
        mode = self._current_mode()
        if mode == engine.MODE_AI:
            self.opt_hint.configure(
                text="只暂卸本地 AI 模型并挂起其他本地 AI 进程，释放显存与内存；浏览器、Stata 等照常使用。"
            )
        elif mode == engine.MODE_DEEP:
            self.opt_hint.configure(
                text="暂卸本地 AI + 冻结浏览器/微信等后台 + 系统级回收；打游戏前用，恢复时自动重载模型。"
            )
        else:
            self.opt_hint.configure(
                text="只冻结 Stata 统计软件并回收内存；不暂卸本地 AI 模型，也不冻结浏览器等后台。"
            )

    def _show_hero_body(self, active: bool) -> None:
        """切换主卡片内容：隐藏的一侧必须真正取消映射，否则它的文字会透在另一侧上面。"""
        show, hide = (self.active_body, self.idle_body) if active else (self.idle_body, self.active_body)
        try:
            hide.place_forget()
            show.place(x=8, y=8, relwidth=1, width=-16, relheight=1, height=-16)
            show.lift()
            self.hero.update_idletasks()
        except Exception as exc:
            log(f"show hero body failed: {exc}")

    def _idle_btn_text(self) -> str:
        mode = self._current_mode()
        if mode == engine.MODE_AI:
            return "暂卸本地 AI，腾出显存"
        if mode == engine.MODE_DEEP:
            return "一键腾出内存与显存"
        return "一键腾出内存"

    def _render_idle(self) -> None:
        self._show_hero_body(False)
        self.main_btn.configure(
            text=self._idle_btn_text(), fg_color=C_BLUE_BTN, hover_color=C_BLUE_BTN_HOVER,
        )
        self.status_pill.configure(text="待机中", text_color=C_ACCENT, fg_color="#0E2438")
        self._refresh_idle_texts()
        self._refresh_active_info()

    @staticmethod
    def _reclaimed_mb(report: dict) -> float:
        trimmed = float((report or {}).get("trimmed_ws_mb", 0) or 0)
        freed = float((report or {}).get("freed_avail_mb", 0) or 0)
        return max(trimmed, freed)

    def _refresh_idle_texts(self) -> None:
        if self.active or self.busy:
            return
        if self.show_last_restore and self.last_restore:
            prev = self.last_restore.get("previous") or {}
            trimmed = self._reclaimed_mb(prev)
            dur = float(self.last_restore.get("duration_sec", 0) or 0)
            resumed = int(self.last_restore.get("resumed_count", 0) or 0)
            self.idle_kicker.configure(text="已恢复原状", text_color=C_GREEN_BRIGHT)
            self.idle_title.configure(text=f"上次让路腾出 {fmt_mb(trimmed)}" if trimmed > 0 else "上次让路已恢复")
            prev_ai = (prev or {}).get("mode") == engine.MODE_AI
            if prev_ai:
                if resumed > 0:
                    self.idle_desc1.configure(text=f"持续 {fmt_duration(dur)} · {resumed} 个本地 AI 进程已恢复运行")
                else:
                    self.idle_desc1.configure(text=f"持续 {fmt_duration(dur)} · 其他程序未受影响")
            elif resumed > 0:
                self.idle_desc1.configure(text=f"持续 {fmt_duration(dur)} · {resumed} 个冻结的程序已恢复原位")
            else:
                self.idle_desc1.configure(text=f"持续 {fmt_duration(dur)}")
            stata_infos = (self.pre or {}).get("stata") or []
            ai_now = engine.strata_ai_summary(self.pre)
            if stata_infos:
                ws = sum(float(s.get("ws_mb", 0) or 0) for s in stata_infos)
                if ai_now["strata_running"]:
                    desc2 = f"Stata 运行中（约 {fmt_mb(ws)}）· Strata 本地 AI 运行中"
                else:
                    desc2 = f"当前 Stata：正在运行（约 {fmt_mb(ws)}）"
            elif ai_now["strata_running"]:
                desc2 = "当前 Strata 本地 AI：正在运行" + ("（模型已加载）" if ai_now["strata_loaded"] else "")
            elif ai_now["any_ai_running"]:
                desc2 = "当前 Ollama 等本地 AI：正在运行"
            else:
                desc2 = "当前 Stata / 本地 AI：未运行"
            self.idle_desc2.configure(text=desc2, text_color=C_MUTED)
            ai_reload = (self.last_restore or {}).get("ai_reload")
            if ai_reload:
                if ai_reload.get("ok"):
                    hint = "本地 AI 模型已重新加载完成；内存会随程序使用按需换回，属于正常现象。"
                    self.idle_hint.configure(text=hint, text_color=C_DIM)
                else:
                    hint = "本地 AI 模型未能自动重载，请打开 Strata 手动加载一次；其他程序与内存不受影响。"
                    self.idle_hint.configure(text=hint, text_color=C_AMBER)
            else:
                self.idle_hint.configure(text="内存不会瞬间全部搬回，程序用到哪部分就会自动加载哪部分，属于正常现象。", text_color=C_DIM)
            return

        if self.recovered_notice and not self.active:
            n = self.recovered_notice
            self.idle_kicker.configure(text="已自动恢复", text_color=C_GREEN_BRIGHT)
            self.idle_title.configure(text=f"已恢复上次挂起的 {n} 个程序")
            self.idle_desc1.configure(text="上次助手意外退出，启动时已自动把它们恢复运行。")
            self.idle_desc2.configure(text="如果 Stata 窗口仍无响应，请检查其状态或重新启动。")
            if getattr(self.engine, "ai_recovering", False):
                hint = "上次暂卸的本地 AI 模型正在后台重新加载（约 40 秒），完成后即可正常使用。"
            else:
                hint = "关闭窗口只会缩到系统托盘；如需退出，请从托盘菜单选择“恢复并退出”，避免留下冻结的程序。"
            self.idle_hint.configure(text=hint, text_color=C_DIM)
            return

        pre = self.pre or {}
        stata_infos = pre.get("stata") or []
        apps = pre.get("apps") or []
        trims = pre.get("trim") or []
        mode = self._current_mode()
        deep = (mode == engine.MODE_DEEP)
        ai_mode = (mode == engine.MODE_AI)
        ai_big = (pre.get("local_ai") or {}).get("big") or []
        ai_loaded = any(i.get("loaded") for i in ai_big)
        ai_small = (pre.get("local_ai") or {}).get("small_loaded") or []
        ai_procs = pre.get("ai_procs") or []
        ai_other = [p for p in ai_procs if p.get("kind") == "other"]
        ai_proc_ws = sum(float(p.get("ws_mb", 0) or 0) for p in ai_procs)
        if ai_small:
            ai_loaded = True

        # ---- AI 让路模式：只处理本地 AI，不冻结任何其他软件 ----
        if ai_mode:
            if ai_loaded:
                self.idle_kicker.configure(text="AI 让路已就绪", text_color=C_GREEN_BRIGHT)
                self.idle_title.configure(text="可暂卸本地 AI · 腾出约 6GB 显存")
                desc1 = "只暂卸本地 AI 模型并回收其占用；浏览器、Stata、微信等照常使用。"
            elif ai_procs:
                self.idle_kicker.configure(text="AI 让路已就绪", text_color=C_GREEN_BRIGHT)
                self.idle_title.configure(text=f"发现 {len(ai_procs)} 个本地 AI 进程可让路")
                desc1 = "将挂起其他本地大模型进程并回收内存；浏览器、Stata 等照常使用。"
            else:
                self.idle_kicker.configure(text="AI 让路 · 待机", text_color=C_ACCENT)
                self.idle_title.configure(text="未检测到运行中的本地 AI")
                desc1 = "打开 Strata、Ollama 等本地 AI 后再点；本模式不会动 Stata 和其他软件。"
            if ai_procs:
                names = "、".join(f"{p['display']} {fmt_mb(p.get('ws_mb', 0))}" for p in ai_procs[:2])
                more = f" 等 {len(ai_procs)} 个" if len(ai_procs) > 2 else ""
                desc2 = f"当前本地 AI 内存约 {fmt_mb(ai_proc_ws)}：{names}{more}"
                preview = "本地 AI：" + " · ".join(f"{p['display'][:10]} {fmt_mb(p.get('ws_mb', 0))}" for p in ai_procs[:3])
            else:
                desc2 = "当前没有运行中的本地 AI 进程"
                preview = "当前名单：无（本地 AI 未运行）"
            self.idle_desc1.configure(text=desc1)
            self.idle_desc2.configure(text=desc2, text_color=C_MUTED)
            if ai_loaded:
                hint = "AI 让路模式：只暂卸本地模型、挂起其他本地 AI 进程；不冻结 Stata、浏览器、微信，恢复时自动重载（约 40 秒）。"
            elif ai_procs:
                hint = "AI 让路模式：只挂起并回收本地 AI 进程，其他软件完全不受影响；再按一次即可恢复。"
            else:
                hint = "AI 让路模式：只处理本地大模型与本地 AI 进程，其他软件完全不冻结、不回收。"
            self.idle_hint.configure(text=hint, text_color=C_DIM)
            self.apps_preview.configure(text=preview)
            return

        if stata_infos:
            ws = sum(float(s.get("ws_mb", 0) or 0) for s in stata_infos)
            self.idle_kicker.configure(text="准备就绪", text_color=C_ACCENT)
            self.idle_title.configure(text=f"Stata 正在运行 · 约 {fmt_mb(ws)}")
            if len(stata_infos) > 1:
                desc1 = f"检测到 {len(stata_infos)} 个 Stata 进程；会一起冻结并回收，不会关闭。"
            else:
                desc1 = "冻结 Stata 并回收内存；不会关闭，也不会丢未保存内容。"
        elif ai_loaded:
            # 没有 Stata，但本地 AI 正占着约 6GB 显存：别再显示“未检测到 Stata”让人误以为没东西可腾
            if deep:
                self.idle_kicker.configure(text="深度模式已就绪", text_color=C_GREEN_BRIGHT)
                self.idle_title.configure(text="可暂卸本地 AI · 腾出约 6GB 显存")
                desc1 = "点按钮将暂卸本地 AI 模型释放显存，并冻结后台程序。"
            else:
                self.idle_kicker.configure(text="标准模式 · 本地 AI 运行中", text_color=C_ACCENT)
                self.idle_title.configure(text="Strata 本地 AI 正占用约 6GB 显存")
                desc1 = "切到“AI 让路”再点按钮即可暂卸模型、释放显存；标准模式只回收内存。"
        else:
            ai_now = engine.strata_ai_summary(pre)
            self.idle_kicker.configure(text="准备就绪", text_color=C_ACCENT)
            if ai_now["strata_running"]:
                self.idle_title.configure(text="Strata 本地 AI 已启动 · 模型未加载")
                desc1 = "点按钮可回收内存；要释放显存请等模型加载后切到“AI 让路”。"
            elif ai_now["any_ai_running"]:
                self.idle_title.configure(text="检测到本地 AI 进程 · 模型未加载")
                desc1 = "点按钮可回收内存；要释放显存请等模型加载后切到“AI 让路”。"
            else:
                self.idle_title.configure(text="未检测到 Stata")
                desc1 = "启动 Stata 后再点，会一起冻结；现在仍可清理其他后台程序。"

        trim_total = sum(float(t.get("ws_mb", 0) or 0) for t in trims)
        if trims:
            names = "、".join(t["display"] for t in trims[:3])
            if len(trims) > 3:
                names += " 等"
            prefix = "深度模式回收" if deep else "可回收"
            desc2 = f"{prefix}约 {fmt_mb(trim_total)}：{names}"
            preview = "大户：" + " · ".join(f"{t['display'][:12]} {fmt_mb(t['ws_mb'])}" for t in trims[:3])
        else:
            desc2 = "当前没有其他需要处理的后台程序。"
            preview = "当前名单：无（只处理 Stata）" if stata_infos else "当前名单：无"

        self.idle_desc1.configure(text=desc1)
        self.idle_desc2.configure(text=desc2, text_color=C_MUTED)
        if deep:
            if ai_loaded:
                hint = "深度模式已开启：将暂卸本地 AI 模型释放约 6GB 显存，并冻结带窗口的后台程序；恢复时自动重载（约 40 秒）。"
            else:
                hint = "深度模式已开启：将冻结带窗口的后台程序并回收全部内存；本地 AI 模型当前未加载，无需暂卸。"
        else:
            hint = "标准模式：只冻结 Stata 统计软件并回收内存；想释放本地 AI 的 6GB 显存，请把上方切换到“AI 让路”。"
        self.idle_hint.configure(text=hint, text_color=C_DIM)
        self.apps_preview.configure(text=preview)

    @staticmethod
    def _report_mode(report: dict | None) -> str:
        r = report or {}
        mode = r.get("mode")
        if mode in MODE_LABELS:
            return mode
        return engine.MODE_DEEP if r.get("deep_pause") else engine.MODE_STANDARD

    def _render_active(self, report: dict) -> None:
        self._show_hero_body(True)
        ai_mode = (self._report_mode(report) == engine.MODE_AI)
        self.main_btn.configure(
            text="恢复本地 AI" if ai_mode else "恢复程序运行",
            fg_color=C_GREEN_BTN, hover_color=C_GREEN_BTN_HOVER,
        )
        self.status_pill.configure(
            text="AI 让路中" if ai_mode else "游戏模式中", text_color="#06251C", fg_color=C_GREEN,
        )
        self._refresh_active_info()
        ai_ok = any(e.get("ok") for e in ((report or {}).get("local_ai") or {}).get("big", []))
        if ai_mode:
            self.apps_preview.configure(
                text="已暂卸本地 AI 模型；其他软件照常运行，恢复时模型约 40 秒自动重载。"
                if ai_ok
                else "本地 AI 进程已挂起或回收；其他软件未受影响，再按一次即可恢复。"
            )
        else:
            self.apps_preview.configure(
                text="已暂卸本地 AI 模型；恢复时程序回原位，模型约 40 秒自动重载。"
                if ai_ok
                else "程序已冻结或回收；再按一次按钮即可恢复原状。"
            )
        self._update_elapsed_text()

    def _refresh_active_info(self) -> None:
        if not self.active or not self.report:
            return
        r = self.report
        ai_mode = (self._report_mode(r) == engine.MODE_AI)
        shown = self._reclaimed_mb(r)
        self.act_title.configure(
            text=f"已腾出 {fmt_mb(shown)}" if shown > 0 else "本次未回收到内存",
            text_color=C_GREEN_BRIGHT if shown > 0 else C_AMBER,
        )

        bm = r.get("before_mem") or {}
        am = r.get("after_mem") or {}
        avail_txt = ""
        if bm.get("avail_mb") is not None and am.get("avail_mb") is not None:
            avail_txt = f"可用 {bm['avail_mb'] / 1024:.1f}→{am['avail_mb'] / 1024:.1f} GB"

        lai_now = r.get("local_ai") or {}
        ai_ok_entries = [e for e in (lai_now.get("big") or []) if e.get("ok")]
        ai_busy = any((e.get("error") or "") == "busy" for e in (lai_now.get("big") or []))
        ai_ok = bool(ai_ok_entries)

        if ai_mode:
            ai_paused = int(r.get("ai_procs_paused_count", 0) or 0)
            if ai_ok_entries:
                if ai_paused:
                    desc1 = f"已暂卸本地 AI 模型，挂起 {ai_paused} 个其他 AI 进程"
                else:
                    desc1 = "已暂卸本地 AI 模型；其他软件照常运行"
            elif ai_paused:
                desc1 = f"已挂起 {ai_paused} 个本地 AI 进程；其他软件照常运行"
            elif ai_busy:
                desc1 = "本地 AI 正在生成，本次未能暂卸"
            else:
                desc1 = "未发现可暂卸的本地 AI 模型"
            self.act_desc1.configure(text=desc1)

            ai_saved = float(r.get("ai_procs_saved_mb", 0) or 0)
            ai_cnt = int(r.get("ai_procs_count", 0) or 0)
            tops_ai = r.get("top_trimmed") or []
            if ai_saved >= 1 and ai_cnt:
                top = tops_ai[0] if tops_ai else {}
                top_txt = (
                    f"（{top['display']} 等 {ai_cnt} 个）" if top.get("display") else ""
                )
                desc2 = f"本地 AI 回收 {fmt_mb(ai_saved)}{top_txt}"
            else:
                desc2 = "本地 AI 进程已暂卸/回收"
            if avail_txt:
                desc2 += "；" + avail_txt
            self.act_desc2.configure(text=desc2)
        else:
            sc = int(r.get("stata_count", 0) or 0)
            ss = int(r.get("stata_suspended_count", 0) or 0)
            if sc > 0:
                if ss >= sc:
                    desc1 = f"Stata 已挂起：{sc} 个进程，释放 {fmt_mb(r.get('stata_saved_mb', 0))}"
                elif ss > 0:
                    desc1 = f"Stata 仅部分挂起（{ss}/{sc}），释放 {fmt_mb(r.get('stata_saved_mb', 0))}；建议以管理员身份运行"
                else:
                    desc1 = f"Stata 未能挂起，仅回收了 {fmt_mb(r.get('stata_saved_mb', 0))}；请以管理员身份运行"
            else:
                if ai_ok_entries:
                    vd = max(0.0, float(r.get("vram_delta_mb", 0) or 0))
                    if vd >= 64:
                        desc1 = f"未发现 Stata；已暂卸本地 AI 模型，释放显存 {fmt_mb(vd)}"
                    else:
                        desc1 = "未发现 Stata；已暂卸本地 AI 模型"
                else:
                    desc1 = "Stata 统计软件未运行，本次只处理了其他后台程序"
            self.act_desc1.configure(text=desc1)

            oc = int(r.get("others_count", 0) or 0)
            op = int(r.get("others_paused_count", 0) or 0)
            all_saved = float(r.get("all_procs_saved_mb", 0) or 0)
            all_cnt = int(r.get("all_procs_trimmed_count", 0) or 0)
            bg_saved = float(r.get("others_saved_mb", 0) or 0) + all_saved
            tops = r.get("top_trimmed") or []
            top_txt = "、".join(f"{t['display']} {fmt_mb(t['saved_mb'])}" for t in tops[:1])
            if bg_saved >= 1:
                pause_txt = f"已暂停 {op} 个，" if (r.get("deep_pause") and op) else ""
                desc2 = f"{pause_txt}后台回收 {fmt_mb(bg_saved)}"
                if top_txt:
                    desc2 += f"（{top_txt} 等 {all_cnt + oc} 个）"
            else:
                desc2 = "没有其他后台程序需要回收"
            if avail_txt:
                desc2 += "；" + avail_txt
            self.act_desc2.configure(text=desc2)

        bv, av = r.get("before_vram"), r.get("after_vram")
        delta = r.get("vram_delta_mb")
        if not bv or not av or delta is None:
            vram_text = "未检测到 NVIDIA 显卡，无法读取显存变化"
        else:
            b_gb, a_gb = bv["used_mb"] / 1024, av["used_mb"] / 1024
            d = float(delta)
            if d >= 64:
                vram_text = f"显存 {b_gb:.1f}→{a_gb:.1f} GB（释放 {fmt_mb(d)}）"
                if ai_ok:
                    vram_text += " · 本地 AI 已暂卸"
            elif d <= -64:
                vram_text = f"显存 {b_gb:.1f}→{a_gb:.1f} GB（暂时上升，可能有其他程序占用）"
                if ai_ok:
                    vram_text += " · 本地 AI 已暂卸"
            elif ai_ok:
                vram_text = f"显存 {b_gb:.1f}→{a_gb:.1f} GB · 本地 AI 已暂卸"
            elif ai_busy:
                vram_text = f"显存 {b_gb:.1f} GB：本地 AI 正在生成，本次未能暂卸"
            elif ai_mode:
                vram_text = f"显存基本持平（{b_gb:.1f}→{a_gb:.1f} GB）；未发现可暂卸的本地 AI 模型"
            else:
                vram_text = f"显存基本持平（{b_gb:.1f}→{a_gb:.1f} GB）；Stata 本身几乎不占显存"
        self.act_vram.configure(text=vram_text)

        if ai_mode:
            ai_paused_now = int(r.get("ai_procs_paused_count", 0) or 0)
            if ai_ok:
                tip = "按 Ctrl+Alt+G 恢复：重新加载本地 AI 模型（约 40 秒）。"
            elif ai_paused_now:
                tip = "按 Ctrl+Alt+G 或点下方按钮恢复：恢复本地 AI 进程，马上就好。"
            else:
                tip = "按 Ctrl+Alt+G 或点下方按钮恢复；其他程序未被冻结。"
        elif ai_ok:
            tip = "按 Ctrl+Alt+G 恢复：先恢复程序，本地 AI 模型随后自动重载（约 40 秒）。"
        elif not r.get("admin", False):
            tip = "未以管理员身份运行：系统缓存未清理；右键“以管理员身份运行”可释放更多。"
        else:
            sysc = r.get("system_cleanup") or {}
            purge_ok = bool(sysc.get("standby_purged"))
            tip = "按 Ctrl+Alt+G 或点下方按钮恢复；恢复后程序会按需加载内存。"
            if not purge_ok:
                tip = "按 Ctrl+Alt+G 或点下方按钮恢复；系统待机内存清理未成功（可能被安全软件拦截）。"
        self.act_tip.configure(text=tip)

    def _update_elapsed_text(self) -> None:
        if self.active and self.active_started_at:
            elapsed = time.time() - self.active_started_at
            prefix = "AI 让路中" if self._report_mode(self.report) == engine.MODE_AI else "游戏模式进行中"
            self.act_kicker.configure(text=f"{prefix} · 已让路 {fmt_duration(elapsed)}")

    def _tick_elapsed(self) -> None:
        if self.quitting:
            return
        self._update_elapsed_text()
        self.root.after(500, self._tick_elapsed)

    def _apply_metrics(self, data: dict) -> None:
        mem = data.get("mem") or {}
        vram = data.get("vram")
        self.metrics = mem
        self.vram = vram
        if data.get("pre") is not None:
            self.pre = data["pre"]

        total = float(mem.get("total_mb", 0) or 0)
        avail = float(mem.get("avail_mb", 0) or 0)
        pct = float(mem.get("percent", 0) or 0)
        if total > 0:
            self.ram_value.configure(text=f"{avail / 1024:.1f} GB")
            self.ram_pct.configure(text=f"已用 {pct:.0f}%")
            self.ram_bar.set(max(0.0, min(1.0, pct / 100.0)))
            self.ram_bar.configure(progress_color=C_AMBER if pct >= 88 else C_ACCENT)
            used = float(mem.get("used_mb", 0) or 0) or max(0.0, total - avail)
            self.ram_sub.configure(text=f"共 {total / 1024:.1f} GB · 已用 {used / 1024:.1f} GB")
        else:
            self.ram_value.configure(text="-- GB")
            self.ram_sub.configure(text="读取失败")

        if vram:
            vu, vt, vp = float(vram["used_mb"]), float(vram["total_mb"]), float(vram["percent"])
            self.vram_value.configure(text=f"{vu / 1024:.1f} GB")
            self.vram_pct.configure(text=f"已用 {vp:.0f}%")
            self.vram_bar.set(max(0.0, min(1.0, vp / 100.0)))
            self.vram_bar.configure(progress_color=C_AMBER if vp >= 88 else C_PURPLE)
            self.vram_sub.configure(text=f"共 {vt / 1024:.1f} GB")
        else:
            self.vram_value.configure(text="不可用")
            self.vram_pct.configure(text="")
            self.vram_bar.set(0)
            self.vram_sub.configure(text="未检测到 NVIDIA 显卡")

        if not self.active and not self.busy:
            self._refresh_idle_texts()

    # ------------------------------------------------------------------
    # 监控线程与队列
    # ------------------------------------------------------------------
    def _start_monitor(self) -> None:
        t = threading.Thread(target=self._monitor_loop, name="metrics", daemon=True)
        t.start()

    def _monitor_loop(self) -> None:
        last_pre = 0.0
        while not self._stop_monitor:
            try:
                now = time.time()
                pre = None
                if not self.active and now - last_pre >= 2.0:
                    pre = self.engine.precheck()
                    last_pre = now
                mem = winmem.get_memory_status()
                vram = winmem.query_vram()
                self.q.put(("metrics", {"mem": mem, "vram": vram, "pre": pre}))
            except Exception as exc:
                log(f"monitor error: {exc}")
            self._wake.wait(2.0)
            self._wake.clear()

    def _drain_queue(self) -> None:
        if self.quitting:
            return
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "metrics":
                    self._apply_metrics(item[1])
                elif kind == "started":
                    _, report, source = item
                    self.busy = False
                    self.busy_kind = None
                    self.active = True
                    self.active_started_at = float(report.get("started_at") or time.time())
                    self.report = report
                    self.show_last_restore = False
                    self.recovered_notice = 0
                    self._set_busy_ui(False)
                    self._render_active(report)
                    self._update_tray()
                    self._wake.set()
                    if self.root.state() != "normal":
                        self._notify_tray(self._tray_done_text(report))
                    self._auto_hide_later()
                elif kind == "restored":
                    _, r, source = item
                    self.busy = False
                    self.busy_kind = None
                    self.active = bool(self.engine.active)
                    if r.get("failed_count", 0) > 0:
                        self._set_busy_ui(False)
                        self._apply_state_to_ui()
                        messagebox.showwarning(
                            "部分程序未能恢复",
                            f"有 {r['failed_count']} 个程序未能恢复运行。\n请保持助手开启，再点一次“恢复程序运行”重试；若仍失败，请重启电脑。",
                            parent=self.root,
                        )
                    else:
                        self.active_started_at = None
                        self.last_restore = r
                        self.show_last_restore = True
                        self.busy = False
                        self.busy_kind = None
                        self._set_busy_ui(False)
                        self._render_idle()
                        if source in ("ui", "hotkey", "tray_toggle"):
                            self.show_window()
                    self._update_tray()
                    self._wake.set()
                elif kind == "error":
                    _, phase, msg, source = item
                    self.busy = False
                    self.busy_kind = None
                    self.active = bool(self.engine.active)
                    self._set_busy_ui(False)
                    self._apply_state_to_ui()
                    self._wake.set()
                    messagebox.showerror(
                        "操作没有完全成功",
                        f"{'腾出内存' if phase == 'start' else '恢复程序'}时出错：\n\n{msg}\n\n助手已尽量回滚；Stata 和你的文件不会被关闭或删除。",
                        parent=self.root,
                    )
                elif kind == "quit_done":
                    _, r = item
                    if r and r.get("failed_count", 0) > 0:
                        self.busy = False
                        self.busy_kind = None
                        self.active = True
                        self._apply_state_to_ui()
                        messagebox.showwarning(
                            "部分程序未能恢复",
                            f"有 {r['failed_count']} 个程序未能恢复运行，助手将继续保留在托盘中。\n请稍后重试“恢复并退出”。",
                            parent=self.root,
                        )
                    else:
                        self._finish_quit()
                elif kind == "tray_show":
                    self.show_window()
                elif kind == "tray_toggle":
                    self.on_toggle("tray_toggle")
                elif kind == "tray_quit":
                    self.quit_app()
        except queue.Empty:
            pass
        except Exception as exc:
            log(f"drain queue error: {exc}")
        if not self.quitting:
            self.root.after(80, self._drain_queue)

    # ------------------------------------------------------------------
    # 操作：腾出 / 恢复
    # ------------------------------------------------------------------
    def _set_busy_ui(self, busy: bool) -> None:
        if busy:
            if self.busy_kind == "start":
                mode = self._current_mode()
                self.main_btn.configure(text="正在腾出显存与内存…" if mode == engine.MODE_AI else "正在腾出内存…",
                                        fg_color="#1D4ED8", hover_color="#1D4ED8")
                if mode == engine.MODE_AI:
                    self.sub_label.configure(text="正在暂卸本地 AI 并回收其显存与内存（约 5–8 秒）")
                elif mode == engine.MODE_DEEP:
                    self.sub_label.configure(text="正在暂卸本地 AI 模型、冻结后台并回收内存（约 8–12 秒）")
                else:
                    self.sub_label.configure(text="正在冻结 Stata 并回收全部后台内存，请稍候（约 2–5 秒）")
            elif self.busy_kind == "restore":
                ai_mode = self._report_mode(self.report) == engine.MODE_AI
                self.main_btn.configure(text="正在恢复本地 AI…" if ai_mode else "正在恢复程序…",
                                        fg_color="#0B8563", hover_color="#0B8563")
                if self._ai_reload_pending():
                    if ai_mode:
                        self.sub_label.configure(text="正在重新加载本地 AI 模型（约 40 秒），其他程序可用")
                    else:
                        self.sub_label.configure(text="正在恢复程序；本地 AI 模型同时重新加载（约 40 秒）")
                elif ai_mode:
                    self.sub_label.configure(text="正在恢复本地 AI 进程，马上就好")
                else:
                    self.sub_label.configure(text="正在恢复 Stata 和后台程序，马上就好")
            elif self.busy_kind == "quit":
                self.main_btn.configure(text="正在恢复并退出…", fg_color="#0B8563", hover_color="#0B8563")
                if self._ai_reload_pending():
                    self.sub_label.configure(text="先恢复所有程序，再重新加载本地 AI 模型（约 40 秒）")
                else:
                    self.sub_label.configure(text="先恢复所有程序，再关闭助手")
        else:
            self.sub_label.configure(text="全局热键 Ctrl+Alt+G · 开始后自动缩到系统托盘")
            if self.active:
                ai_mode = self._report_mode(self.report) == engine.MODE_AI
                self.main_btn.configure(
                    text="恢复本地 AI" if ai_mode else "恢复程序运行",
                    fg_color=C_GREEN_BTN, hover_color=C_GREEN_BTN_HOVER,
                )
            else:
                self.main_btn.configure(text=self._idle_btn_text(), fg_color=C_BLUE_BTN, hover_color=C_BLUE_BTN_HOVER)

    def _ai_reload_pending(self) -> bool:
        try:
            return engine.localai.pending((self.engine.session or {}).get("local_ai"))
        except Exception:
            return False

    def on_toggle(self, source: str = "ui") -> None:
        if self.busy or self.quitting:
            return
        if self.active:
            self.busy = True
            self.busy_kind = "restore"
            self._set_busy_ui(True)
            threading.Thread(target=self._worker_restore, args=(source,), daemon=True).start()
            return

        pre = self.pre
        if pre is None:
            try:
                pre = self.engine.precheck()
                self.pre = pre
            except Exception:
                pre = {"stata": [], "apps": [], "ai_procs": [], "admin": winmem.is_admin()}
        mode = self._current_mode()
        body = no_stata_prompt(pre, mode=mode)
        if body is not None:
            if self.root.state() != "normal":
                self.show_window()
                self.root.update_idletasks()
            title = no_stata_prompt_title(pre, mode)
            ok = messagebox.askyesno(title, body, parent=self.root)
            if not ok:
                return
        self.busy = True
        self.busy_kind = "start"
        self._set_busy_ui(True)
        threading.Thread(target=self._worker_start, args=(mode, source), daemon=True).start()

    def _worker_start(self, mode: str, source: str) -> None:
        try:
            report = self.engine.start(mode=mode)
            self.q.put(("started", report, source))
        except Exception as exc:
            log(f"worker start error: {exc}")
            self.q.put(("error", "start", str(exc), source))

    def _worker_restore(self, source: str) -> None:
        try:
            r = self.engine.restore()
            self.q.put(("restored", r, source))
        except Exception as exc:
            log(f"worker restore error: {exc}")
            self.q.put(("error", "restore", str(exc), source))

    def _auto_hide_later(self) -> None:
        try:
            if self._hide_job:
                self.root.after_cancel(self._hide_job)
        except Exception:
            pass
        self._hide_job = self.root.after(2200, self._auto_hide)

    def _auto_hide(self) -> None:
        self._hide_job = None
        if self.active and not self.busy and self.tray_ok and self.root.state() == "normal":
            self.hide_to_tray(notify=False)
            if self.report:
                self._notify_tray(self._tray_done_text(self.report))

    def _tray_done_text(self, report: dict) -> str:
        vram = float((report or {}).get("vram_delta_mb", 0) or 0)
        vram_note = f"、显存 {fmt_mb(vram)}" if vram >= 1024 else ""
        if self._report_mode(report) == engine.MODE_AI:
            return f"已暂卸本地 AI，腾出 {fmt_mb(self._reclaimed_mb(report))} 内存{vram_note}，按 Ctrl+Alt+G 恢复"
        return f"已腾出 {fmt_mb(self._reclaimed_mb(report))} 内存{vram_note}，按 Ctrl+Alt+G 或双击托盘图标恢复"

    def _on_mode_change(self, *_args) -> None:
        mode = self._current_mode()
        self.cfg["mode"] = mode
        self.cfg["deep_pause"] = (mode == engine.MODE_DEEP)
        engine.save_config(self.cfg)
        if not self.active and not self.busy:
            self.main_btn.configure(text=self._idle_btn_text())
        self._update_opt_texts()
        self._refresh_idle_texts()
        self._wake.set()

    # ------------------------------------------------------------------
    # 热键：Ctrl+Alt+G
    # ------------------------------------------------------------------
    def _poll_hotkey(self) -> None:
        if self.quitting:
            return
        down = winmem.key_is_down(engine.VK_CONTROL) and winmem.key_is_down(engine.VK_MENU) and winmem.key_is_down(engine.VK_G)
        if down and not self.hotkey_down:
            self.hotkey_down = True
            self.on_toggle("hotkey")
        elif not down:
            self.hotkey_down = False
        self.root.after(70, self._poll_hotkey)

    # ------------------------------------------------------------------
    # 托盘
    # ------------------------------------------------------------------
    def _tray_callback(self, action: str):
        def _cb(icon=None, item=None):
            self.q.put((action,))
        return _cb

    def _tray_menu(self):
        if self.active:
            ai_mode = self._report_mode(self.report) == engine.MODE_AI
            toggle_text = "恢复本地 AI" if ai_mode else "恢复程序运行"
            quit_text = "恢复并退出"
        else:
            toggle_text = "暂卸本地 AI" if self._current_mode() == engine.MODE_AI else "一键腾出内存"
            quit_text = "退出"
        return pystray.Menu(
            pystray.MenuItem("显示主窗口", self._tray_callback("tray_show"), default=True),
            pystray.MenuItem(toggle_text, self._tray_callback("tray_toggle")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(quit_text, self._tray_callback("tray_quit")),
        )

    def _setup_tray(self) -> None:
        try:
            image = rounded_icon(64)
            self.tray_icon = pystray.Icon("StrataGameBoost", image, APP_TITLE, menu=self._tray_menu())
            threading.Thread(target=self._tray_run, name="tray", daemon=True).start()
            self.tray_ok = True
        except Exception as exc:
            self.tray_ok = False
            log(f"tray init failed: {exc}")

    def _tray_run(self) -> None:
        try:
            self.tray_icon.run()
        except Exception as exc:
            self.tray_ok = False
            log(f"tray run failed: {exc}")

    def _update_tray(self) -> None:
        if not self.tray_ok or self.tray_icon is None:
            return
        try:
            if self.active:
                state_txt = "AI 让路中" if self._report_mode(self.report) == engine.MODE_AI else "游戏模式中"
            else:
                state_txt = "待机中"
            title = APP_TITLE + " · " + state_txt
            if self.active and self.report:
                title += f" · 已腾出 {fmt_mb(self._reclaimed_mb(self.report))}"
            self.tray_icon.title = title
            self.tray_icon.menu = self._tray_menu()
            self.tray_icon.update_menu()
        except Exception as exc:
            log(f"update tray failed: {exc}")

    def _notify_tray(self, message: str, title: str = APP_TITLE) -> None:
        if not self.tray_ok or self.tray_icon is None:
            return
        try:
            self.tray_icon.notify(message, title)
        except Exception:
            pass

    def hide_to_tray(self, notify: bool = False) -> None:
        self.root.withdraw()
        if notify:
            self._notify_tray("已缩到系统托盘，双击图标或按 Ctrl+Alt+G 恢复")

    def show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            if self._topmost_job:
                try:
                    self.root.after_cancel(self._topmost_job)
                except Exception:
                    pass
            self._topmost_job = self.root.after(180, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except Exception as exc:
            log(f"show window failed: {exc}")

    # ------------------------------------------------------------------
    # 关闭 / 退出
    # ------------------------------------------------------------------
    def on_close(self) -> None:
        if self.quitting:
            return
        if not self.tray_ok:
            self.quit_app()
            return
        self.hide_to_tray(notify=not self.tray_hint_shown)
        self.tray_hint_shown = True
        if self._hide_job:
            try:
                self.root.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None

    def quit_app(self) -> None:
        if self.quitting:
            return
        if self.busy:
            return
        if self.engine.active:
            self.busy = True
            self.busy_kind = "quit"
            self._set_busy_ui(True)
            threading.Thread(target=self._worker_quit, daemon=True).start()
            return
        self._finish_quit()

    def _worker_quit(self) -> None:
        try:
            r = self.engine.restore()
        except Exception as exc:
            log(f"worker quit restore error: {exc}")
            r = None
        self.q.put(("quit_done", r))

    def _finish_quit(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        self._stop_monitor = True
        self._wake.set()
        try:
            if self.tray_icon is not None:
                self.tray_icon.stop()
        except Exception:
            pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass


# ----------------------------------------------------------------------------
# 单实例与入口
# ----------------------------------------------------------------------------
_SINGLE_MUTEX = None


def acquire_single_instance() -> bool:
    global _SINGLE_MUTEX
    if os.name != "nt":
        return True
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    _SINGLE_MUTEX = k32.CreateMutexW(None, False, "Local\\StrataGameBoost_SingleInstance_v1")
    err = ctypes.get_last_error()
    if not _SINGLE_MUTEX or err in (183, 5):  # ERROR_ALREADY_EXISTS / ERROR_ACCESS_DENIED
        return False
    return True


def main() -> None:
    if hasattr(sys, "frozen") and os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StrataGameBoost.Desktop.1")
        except Exception:
            pass
    if not acquire_single_instance():
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo(APP_TITLE, "Strata 让路助手已经在运行。\n\n请在桌面右下角的系统托盘（可能藏在 ^ 里）找到它。")
        try:
            r.destroy()
        except Exception:
            pass
        return

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    root.withdraw()
    try:
        app = StrataBoostApp(root)
        log(f"app ready admin={winmem.is_admin()} frozen={bool(getattr(sys, 'frozen', False))} mode={app._current_mode()}")
        root.after(60, app.show_window)
        root.mainloop()
    except Exception as exc:
        log(f"fatal: {exc}\n{traceback.format_exc()}")
        try:
            messagebox.showerror(APP_TITLE, f"启动失败：{exc}")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
