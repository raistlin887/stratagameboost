# -*- coding: utf-8 -*-
"""Strata 让路助手核心逻辑：选择后台程序、挂起/回收、恢复与崩溃恢复。"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

import psutil

import localai
import winmem

APP_ID = "StrataGameBoost"
LEGACY_APP_ID = "StataGameBoost"
DATA_DIR = Path(os.environ.get("SGB_DATA_DIR") or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_ID))
if not os.environ.get("SGB_DATA_DIR"):
    # 改名迁移：首次启动时把旧目录（StataGameBoost）里的配置复制过来，保留用户已保存的偏好
    _legacy_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / LEGACY_APP_ID
    if not DATA_DIR.exists() and _legacy_dir.exists():
        try:
            _legacy_cfg = _legacy_dir / "config.json"
            if _legacy_cfg.exists():
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                (DATA_DIR / "config.json").write_bytes(_legacy_cfg.read_bytes())
        except Exception:
            pass
STATE_FILE = DATA_DIR / "state.json"
CONFIG_FILE = DATA_DIR / "config.json"
LOG_FILE = DATA_DIR / "app.log"

# 三种工作模式
MODE_STANDARD = "standard"   # 标准：冻结 Stata、回收内存（不暂卸本地 AI，不冻结后台窗口）
MODE_AI = "ai_only"          # AI 让路：只暂卸本地 AI 模型并挂起其他本地 AI 进程，不冻结其他软件
MODE_DEEP = "deep"           # 深度：AI 让路 + 冻结后台窗口 + 系统级回收（打游戏用）
MODE_VALUES = (MODE_STANDARD, MODE_AI, MODE_DEEP)

DEFAULT_CONFIG = {
    "mode": MODE_STANDARD,
    "deep_pause": False,
}

VK_CONTROL = 0x11
VK_MENU = 0x12
VK_G = 0x47

# Stata 的可执行文件名：StataMP / StataSE / StataBE / StataIC（可带 -64/-32 或 now 前缀）。
# 旧写法 ^(stata|statanow)[a-z0-9._-]*$ 会把本助手自己的 StataGameBoost.exe/StrataGameBoost.exe 误认成 Stata，已收紧。
STATA_RE = re.compile(r"^stata(?:now)?[-_]?(?:mp|se|be|ic)?[-_]?(?:64|32)?$", re.I)

# 绝不暂停/回收的进程名（去掉 .exe 后的小写名）
EXCLUDED_NAMES = {
    # Windows 外壳与系统 UI
    "explorer", "applicationframehost", "systemsettings", "shellexperiencehost",
    "startmenuexperiencehost", "searchhost", "searchapp", "searchui", "textinputhost",
    "ctfmon", "dwm", "sihost", "taskhostw", "runtimebroker", "lockapp", "widgets",
    "widgetservice", "winlogon", "csrss", "wininit", "services", "lsass", "smss",
    "fontdrvhost", "spoolsv", "svchost", "conhost", "dllhost", "wmiprvse",
    # 显卡 / 游戏平台 / 覆盖层 / 语音
    "nvidia overlay", "nvidia share", "nvcontainer", "nvsphelper64", "nvidia web helper",
    "steam", "steamwebhelper", "steamservice", "gameoverlayui", "epicgameslauncher",
    "epicwebhelper", "rockstarlauncher", "rockstarservice", "socialclubhelper",
    "ubisoftconnect", "upc", "upcs", "eadesktop", "eabackgroundservice", "origin",
    "battle.net", "agent", "wegame", "wegamehelper", "riotclientservices",
    "riotclientux", "riotclientuxrender", "galaxylauncher", "galaxyclient", "goggalaxy",
    "xbox", "xboxapp", "gamingservices", "gamingservicesnet", "gamebar", "gamebarftserver",
    "gameinputsvc", "discord", "discordptb", "discordcanary", "overwolf",
    "overwolfbrowser", "rtss", "rtsshalo64", "msiafterburner",
    # 网络 / 加速器 / 远程控制（暂停会导致断网、掉线或远程断开）
    "tailscale-ipn", "tailscaled", "clash", "clash-verge", "clash-meta", "verge-mihomo",
    "v2rayn", "v2ray", "xray", "sing-box", "openvpn-gui", "wireguard", "zerotier",
    "proxifier", "netch", "uu", "uubooster", "uu_helper", "xunyou", "leigod",
    "biubiu", "qiyou", "sunlogin", "todesk", "teamviewer", "rustdesk", "anydesk",
    "parsec", "moonlight", "sunshine",
    # 外设 / 音频工具
    "logioptionsplus", "logioptionsplus_agent", "logioptions", "lghub", "lghub_agent",
    "razer synapse", "razercentral", "rzrcentralservice", "icue", "armoury crate",
    "armourycrateusersession", "nahimic", "voicemeeter", "voicemeeterpro",
    "voicemeeter8", "voicemeeter8x64", "soundswitch", "wave link", "elgato",
    "steelseries gg", "wooting", "keychron",
    # 本助手自身（新旧进程名）、本地 AI 服务 Strata（名字与 Stata 相近，避免误伤）与 WorkBuddy
    "statagameboost", "stratagameboost", "strata", "strata-desktop", "workbuddy", "workbuddy-app",
}

EXCLUDED_NAME_PARTS = (
    "accelerat", "booster", "xunyou", "leigod", "tailscale", "clash", "v2ray",
    "wireguard", "teamviewer", "anydesk", "rustdesk", "todesk", "sunlogin",
    "nvidia", "gamebar", "gameinput", "steam", "epicgames", "riotclient",
)

EXCLUDED_PATH_PARTS = (
    "\\steamapps\\", "\\steam\\", "\\epic games\\", "\\riot games\\", "\\ubisoft\\",
    "\\rockstar games\\", "\\gog galaxy\\", "\\battle.net\\", "\\xboxgames\\",
    "\\modifiablewindowsapps\\", "\\wegame\\", "\\webank\\", "\\games\\", "\\game\\",
)

# 全进程回收工作集时跳过的核心系统进程（即便以管理员运行也不动它们）
TRIM_SKIP_NAMES = {
    "system", "registry", "memcompression", "memory compression", "secure system",
    "system idle process", "system interrupts", "smss", "csrss", "wininit", "services",
    "lsass", "winlogon", "fontdrvhost", "dwm", "sihost", "audiodg", "logonui",
    "consent", "lockapp", "spoolsv", "vmms", "vmcompute", "vmmem",
    # 安全软件保持原样，避免被误认为在干扰防护
    "msmpeng", "mssense", "securityhealthservice", "securityhealthsystray",
    "hipsdaemon", "hipsclient", "hipstray", "wsctrl", "usysdiag",
}

DISPLAY_NAMES = {
    "chrome": "Chrome", "google-chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
    "wechat": "微信", "weixin": "微信", "wecom": "企业微信", "wxwork": "企业微信",
    "qq": "QQ", "wps": "WPS", "wpscloudsvr": "WPS 云", "wpsoffice": "WPS",
    "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "outlook": "Outlook",
    "onenote": "OneNote", "dingtalk": "钉钉", "feishu": "飞书", "lark": "飞书",
    "douyin": "抖音", "cloudmusic": "网易云音乐", "qqmusic": "QQ 音乐",
    "baidunetdisk": "百度网盘", "thunder": "迅雷", "telegram": "Telegram",
    "code": "VS Code", "idea64": "IDEA", "pycharm64": "PyCharm", "webstorm64": "WebStorm",
    "notion": "Notion", "obs64": "OBS", "potplayermini64": "PotPlayer", "vlc": "VLC",
    "bilibili": "哔哩哔哩", "iqiyi": "爱奇艺", "youku": "优酷", "qqplayer": "QQ 影音",
    "everything": "Everything", "listary": "Listary", "snipaste": "Snipaste",
    "tim": "TIM", "alist": "AList", "motrix": "Motrix", "idman": "IDM",
    "photoshop": "Photoshop", "illustrator": "Illustrator", "premiere": "Premiere",
    "afterfx": "After Effects", "blender": "Blender", "figma": "Figma",
    "cursor": "Cursor", "windsurf": "Windsurf", "trae": "Trae",
    "strata": "Strata 本地AI", "strata-desktop": "Strata 控制端",
    "ollama": "Ollama", "ollama app": "Ollama", "ollama_llama_server": "Ollama",
    "lm studio": "LM Studio", "lmstudio": "LM Studio", "lms": "LM Studio", "llmster": "LM Studio",
    "llama-server": "llama.cpp", "llama-cli": "llama.cpp", "llama-simple": "llama.cpp",
    "llamafile": "llamafile", "koboldcpp": "KoboldCpp", "gpt4all": "GPT4All", "jan": "Jan",
    "vllm": "vLLM", "sglang": "SGLang", "text-generation-launcher": "TGI",
    "text-generation-server": "TGI", "tabbyapi": "TabbyAPI",
    "workbuddy": "WorkBuddy", "workbuddy-app": "WorkBuddy",
    "explorer": "资源管理器", "msedge": "Edge", "msedgewebview2": "Edge 网页组件",
    "svchost": "系统服务", "node": "Node.js", "powershell": "PowerShell", "python": "Python",
    "wetype_server": "微信输入法", "searchhost": "Windows 搜索",
    "startmenuexperiencehost": "开始菜单", "textinputhost": "输入法宿主",
}

# --------------------------------------------------------------------------
# 本地大模型 / 生成式 AI 软件进程识别（AI 让路模式只动这些进程）
# --------------------------------------------------------------------------
# 分类：strata（Strata 引擎/控制端）、ollama（Ollama）—— 模型通过各自 API 卸载，进程不挂起；
#       other（LM Studio / llama.cpp / vLLM / ComfyUI 等）—— 挂起进程并回收工作集，恢复时恢复运行。
AI_PROC_KINDS = {
    "strata": "strata", "strata-server": "strata", "strata-engine": "strata", "strata-desktop": "strata",
    "ollama": "ollama", "ollama app": "ollama", "ollama_llama_server": "ollama",
    "lm studio": "other", "lmstudio": "other", "lms": "other", "llmster": "other",
    "llama-server": "other", "llama-cli": "other", "llama-simple": "other", "llamafile": "other",
    "koboldcpp": "other", "koboldcpp-nocuda": "other", "koboldcpp-cuda": "other",
    "gpt4all": "other", "jan": "other", "vllm": "other", "sglang": "other",
    "text-generation-launcher": "other", "text-generation-server": "other", "tabbyapi": "other",
}
AI_PROC_PREFIXES = ("koboldcpp", "llama-server", "llama-cli", "lmstudio", "lm studio", "strata-")
# 按可执行文件路径识别（覆盖名字不在上表里的进程，如 python 跑的 vLLM / ComfyUI）
AI_EXE_PATH_PARTS = (
    "\\lm studio\\", "\\lmstudio\\", "\\ollama\\", "\\koboldcpp", "\\gpt4all\\",
    "\\jan\\", "\\text-generation-webui", "\\tabbyapi", "\\comfyui\\", "\\stable-diffusion-webui",
)
# 按命令行识别（仅限解释器类进程，避免误伤普通程序的参数）
AI_CMDLINE_STEMS = {"python", "pythonw", "python3", "py", "uv", "uvicorn", "node", "cmd", "bash", "sh"}
AI_CMDLINE_HINTS = (
    "vllm", "sglang", "text_generation_server", "text-generation-server",
    "llama_cpp.server", "llama-server", "koboldcpp", "tabbyapi", "comfyui", "llamafile",
)


# --------------------------------------------------------------------------
# 日志 / 配置 / 原子写文件
# --------------------------------------------------------------------------
def log(message: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def _atomic_write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception as exc:
        log(f"write {path.name} failed: {exc}")


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_FILE.exists():
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                mode = raw.get("mode")
                if mode in MODE_VALUES:
                    cfg["mode"] = mode
                elif isinstance(raw.get("deep_pause"), bool):
                    # 兼容旧配置：只有 deep_pause 开关的版本
                    cfg["mode"] = MODE_DEEP if raw["deep_pause"] else MODE_STANDARD
                cfg["deep_pause"] = cfg["mode"] == MODE_DEEP
    except Exception as exc:
        log(f"load config failed: {exc}")
    return cfg


def save_config(cfg: dict) -> None:
    mode = cfg.get("mode")
    if mode not in MODE_VALUES:
        mode = MODE_DEEP if cfg.get("deep_pause") else MODE_STANDARD
    clean = {"mode": mode, "deep_pause": mode == MODE_DEEP}
    _atomic_write_json(CONFIG_FILE, clean)


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------
def fmt_mb(mb: float) -> str:
    mb = float(mb or 0)
    if abs(mb) >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.0f} MB"


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def display_name(name: str, title: str = "") -> str:
    stem = (name or "").lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    if stem in DISPLAY_NAMES:
        return DISPLAY_NAMES[stem]
    if stem:
        return stem[:1].upper() + stem[1:]
    return (title or "未命名程序")[:20]


def _stem(name: str) -> str:
    n = (name or "").lower()
    return n[:-4] if n.endswith(".exe") else n


def _alive_same(pid: int, create_time: Optional[float]) -> bool:
    try:
        p = psutil.Process(int(pid))
        if create_time is None:
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        return abs(p.create_time() - float(create_time)) <= 0.05 and p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return False


def _self_and_ancestors() -> set[int]:
    pids = {os.getpid()}
    try:
        p = psutil.Process()
        for parent in p.parents():
            pids.add(parent.pid)
    except Exception:
        pass
    return pids


def _env_pid_set(var: str) -> set[int]:
    """仅供自动化测试：把指定 PID 临时当作 Stata / 后台应用，不影响其他进程。"""
    raw = os.environ.get(var, "")
    out: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


def _is_own_app(name: str) -> bool:
    """本助手自己（当前 StrataGameBoost.exe、旧名 StataGameBoost.exe、测试构建及其它已运行实例）。"""
    stem = _stem(name)
    if not stem:
        return False
    if stem.startswith(("statagameboost", "stratagameboost")):
        return True
    if getattr(sys, "frozen", False):
        return stem == _stem(os.path.basename(sys.executable or ""))
    return False


def is_stata_name(name: str) -> bool:
    if _is_own_app(name):
        return False
    stem = _stem(name)
    return bool(STATA_RE.match(stem or ""))


def is_excluded_app(name: str, exe: str) -> bool:
    if _is_own_app(name):
        return True
    stem = _stem(name)
    exe_low = (exe or "").lower()
    if stem in EXCLUDED_NAMES:
        return True
    for pat in EXCLUDED_NAME_PARTS:
        if pat in stem or pat in exe_low:
            return True
    for part in EXCLUDED_PATH_PARTS:
        if part in exe_low:
            return True
    windir = os.path.normcase(os.environ.get("WINDIR", r"C:\Windows")).rstrip("\\") + "\\"
    exe_norm = os.path.normcase(exe_low)
    if exe_norm.startswith(windir):
        return True
    if "\\windowsapps\\" in exe_norm:
        return True
    return False


# --------------------------------------------------------------------------
# 进程发现
# --------------------------------------------------------------------------
def discover_stata() -> list[dict]:
    found = []
    skip = _self_and_ancestors()
    extra_pids = _env_pid_set("SGB_EXTRA_STATA_PIDS")
    for p in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(p.info["pid"])
            name = p.info.get("name") or ""
            if pid in skip or (not is_stata_name(name) and pid not in extra_pids):
                continue
            try:
                ct = p.create_time()
                ws = p.memory_info().rss / (1024 * 1024)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
            found.append({"pid": pid, "name": name, "display": display_name(name), "create_time": ct, "ws_mb": round(ws, 1)})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def list_background_apps() -> list[dict]:
    """返回正在运行、带可见窗口、可以“让路”的其他应用。"""
    skip_pids = _self_and_ancestors()
    extra_stata_pids = _env_pid_set("SGB_EXTRA_STATA_PIDS")
    extra_app_pids = _env_pid_set("SGB_EXTRA_APP_PIDS")
    by_pid: dict[int, list[winmem.WindowInfo]] = {}
    for w in winmem.enumerate_app_windows():
        by_pid.setdefault(w.pid, []).append(w)

    apps: list[dict] = []
    for pid, wins in by_pid.items():
        if pid in skip_pids:
            continue
        try:
            p = psutil.Process(pid)
            name = p.name() or ""
            if is_stata_name(name) or pid in extra_stata_pids:
                continue
            ct = p.create_time()
            exe = ""
            try:
                exe = p.exe() or ""
            except (psutil.AccessDenied, psutil.ZombieProcess):
                exe = ""
            if not exe:
                # 拿不到路径的通常是受保护/系统进程，跳过
                continue
            if pid not in extra_app_pids and is_excluded_app(name, exe):
                continue
            try:
                ws = p.memory_info().rss / (1024 * 1024)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                ws = winmem.get_process_working_set(pid, ct)
            main_win = next((w for w in wins if not w.minimized), wins[0])
            windows = [
                {
                    "hwnd": w.hwnd,
                    "title": w.title,
                    "minimized": w.minimized,
                    "maximized": w.maximized,
                    "minimized_this_time": False,
                }
                for w in wins
            ]
            apps.append(
                {
                    "pid": pid,
                    "name": name,
                    "display": display_name(name, main_win.title),
                    "title": main_win.title,
                    "exe": exe,
                    "create_time": ct,
                    "ws_mb": round(ws, 1),
                    "windows": windows,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            continue
    apps.sort(key=lambda a: a["ws_mb"], reverse=True)
    return apps


def list_explorer() -> list[dict]:
    out = []
    for p in psutil.process_iter(["pid", "name", "create_time"]):
        try:
            if _stem(p.info.get("name") or "") == "explorer":
                out.append({"pid": p.pid, "create_time": p.info.get("create_time") or p.create_time()})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return out


def trim_all_processes(exclude_pids: Optional[set[int]] = None) -> dict:
    """回收所有可访问进程的工作集（不止带窗口的程序）。

    先用 tasklist 一次性拍下所有进程的工作集，再逐个 EmptyWorkingSet，最后再拍一次；
    比逐进程 OpenProcess 查询快一个数量级，也避开安全软件钩子带来的卡顿。
    返回按释放量排序的记录，用于界面如实展示谁让出了内存。
    """
    skip_pids = _self_and_ancestors() | set(exclude_pids or set())
    skip_pids.add(0)
    before = winmem.list_process_memory()
    targets: list[tuple[int, str, float]] = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(p.info["pid"])
            name = p.info.get("name") or ""
        except (ValueError, TypeError):
            continue
        if pid in skip_pids or pid <= 4 or _stem(name) in TRIM_SKIP_NAMES:
            continue
        ws = float(before.get(pid, 0.0) or 0.0)
        if ws < 1.0:
            continue
        targets.append((pid, name, ws))

    attempted = 0
    failed = 0
    trimmed: list[tuple[int, str, float]] = []
    for pid, name, ws in targets:
        attempted += 1
        if winmem.trim_process(pid):
            trimmed.append((pid, name, ws))
        else:
            failed += 1
    after = winmem.list_process_memory()

    records: list[dict] = []
    for pid, name, ws_before in trimmed:
        ws_after = float(after.get(pid, 0.0) or 0.0)
        saved = max(0.0, ws_before - ws_after)
        if saved >= 2.0:
            records.append(
                {
                    "pid": pid,
                    "name": name,
                    "display": display_name(name),
                    "ws_before": round(ws_before, 1),
                    "ws_after": round(ws_after, 1),
                    "saved_mb": round(saved, 1),
                }
            )
    records.sort(key=lambda r: r["saved_mb"], reverse=True)
    total = sum(r["saved_mb"] for r in records)
    explorer_saved = sum(r["saved_mb"] for r in records if _stem(r["name"]) == "explorer")
    return {
        "total_saved_mb": round(total, 1),
        "explorer_saved_mb": round(explorer_saved, 1),
        "count": len(records),
        "attempted": attempted,
        "failed": failed,
        "records": records,
    }


def list_trim_candidates(limit: int = 6) -> list[dict]:
    """预估可回收的后台进程（按工作集从大到小），用于待机界面展示。"""
    skip_pids = _self_and_ancestors()
    mem = winmem.list_process_memory()
    names: dict[int, str] = {}
    for p in psutil.process_iter(["pid", "name"]):
        try:
            names[int(p.info["pid"])] = p.info.get("name") or ""
        except (ValueError, TypeError):
            continue
    rows: list[dict] = []
    for pid, ws in mem.items():
        try:
            pid = int(pid)
            name = names.get(pid, "")
            if pid in skip_pids or pid <= 4 or not name or _stem(name) in TRIM_SKIP_NAMES:
                continue
            if ws < 16.0:
                continue
            rows.append({"pid": pid, "name": name, "display": display_name(name), "ws_mb": round(ws, 1)})
        except (ValueError, TypeError):
            continue
    rows.sort(key=lambda r: r["ws_mb"], reverse=True)
    return rows[: max(1, int(limit))]


def ai_proc_kind(name: str, exe: str = "", cmdline: str = "") -> Optional[str]:
    """按进程名 / 可执行文件路径 / 命令行判断是否本地大模型软件，返回 strata / ollama / other。"""
    stem = _stem(name)
    if stem in AI_PROC_KINDS:
        return AI_PROC_KINDS[stem]
    if stem.startswith(AI_PROC_PREFIXES):
        return "other"
    exe_low = (exe or "").lower()
    if "\\strata\\" in exe_low:
        return "strata"
    if exe_low and any(part in exe_low for part in AI_EXE_PATH_PARTS):
        return "other"
    cmd_low = (cmdline or "").lower()
    if stem in AI_CMDLINE_STEMS and cmd_low and any(h in cmd_low for h in AI_CMDLINE_HINTS):
        if "\\strata\\" in cmd_low or "\\programs\\strata" in cmd_low:
            return "strata"
        return "other"
    return None


def discover_local_ai_processes() -> list[dict]:
    """发现正在运行的本地大模型 / 生成式 AI 软件进程。

    strata / ollama：模型由本助手调用其自身 API 卸载，进程不挂起（保持可恢复）；
    other：其他本地大模型软件（LM Studio、llama.cpp、vLLM、ComfyUI 等），
           AI 让路模式下回收工作集并挂起进程，恢复时恢复运行。

    测试隔离：设置 SGB_AI_PIDS（逗号分隔 PID）时只把这些进程当作 other 本地 AI 进程，
    避免自动化测试触碰本机真实的 Strata / Ollama。
    """
    skip = _self_and_ancestors()
    override = os.environ.get("SGB_AI_PIDS")
    out: list[dict] = []
    if override is not None:
        for part in override.replace(";", ",").split(","):
            part = part.strip()
            if not part.isdigit():
                continue
            pid = int(part)
            if pid in skip:
                continue
            try:
                p = psutil.Process(pid)
                name = p.name() or ""
                ct = p.create_time()
                ws = p.memory_info().rss / (1024 * 1024)
                try:
                    exe = p.exe() or ""
                except Exception:
                    exe = ""
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, ValueError):
                continue
            out.append(
                {
                    "pid": pid,
                    "name": name,
                    "display": display_name(name, ""),
                    "exe": exe,
                    "create_time": ct,
                    "ws_mb": round(ws, 1),
                    "kind": "other",
                    "suspend": True,
                }
            )
        out.sort(key=lambda a: a["ws_mb"], reverse=True)
        return out

    for p in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(p.info["pid"])
            name = p.info.get("name") or ""
            if pid <= 4 or pid in skip or not name:
                continue
            try:
                exe = p.exe() or ""
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                exe = ""
            stem = _stem(name)
            cmdline = ""
            if stem in AI_CMDLINE_STEMS and stem not in AI_PROC_KINDS and not stem.startswith(AI_PROC_PREFIXES):
                try:
                    cmdline = " ".join(p.cmdline() or [])
                except Exception:
                    cmdline = ""
            kind = ai_proc_kind(name, exe, cmdline)
            if kind is None:
                continue
            try:
                ct = p.create_time()
                ws = p.memory_info().rss / (1024 * 1024)
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            display = display_name(name, "")
            if kind == "strata" and stem in ("python", "pythonw", "python3", "node"):
                display = "Strata 控制端"
            out.append(
                {
                    "pid": pid,
                    "name": name,
                    "display": display,
                    "exe": exe,
                    "create_time": ct,
                    "ws_mb": round(ws, 1),
                    "kind": kind,
                    "suspend": kind == "other",
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    out.sort(key=lambda a: a["ws_mb"], reverse=True)
    return out


def _local_ai_report(ai_plan: Optional[dict]) -> Optional[dict]:
    """把会话里的 local_ai 计划整理成给界面/日志用的报告（不含 api_key）。"""
    if not ai_plan:
        return None
    return {
        "planned": bool(ai_plan.get("planned")),
        "big": [
            {"port": e.get("port"), "model": e.get("model"), "ok": bool(e.get("ok")), "error": e.get("error")}
            for e in (ai_plan.get("big") or [])
        ],
        "small": [
            {"model": e.get("model"), "ok": bool(e.get("ok")), "error": e.get("error")}
            for e in (ai_plan.get("small") or [])
        ],
        "vram_after_mb": ai_plan.get("vram_after_mb"),
    }


def strata_ai_summary(pre: Optional[dict]) -> dict:
    """根据 precheck() 结果概括本地 AI 的运行情况，供界面如实显示“Strata 在运行”。

    只看 Strata 接口探测（local_ai.big）和本地 AI 进程（ai_procs）：
    - strata_running: 有 Strata 实例或 Strata 相关进程（哪怕模型尚未加载）
    - strata_loaded: Strata 大模型已加载
    - ollama_running: Ollama 服务/小模型在运行
    - other_ai_count: 其他本地 AI 进程数（LM Studio / llama-server 等）
    - any_ai_running: 有任意本地 AI 在运行
    """
    pre = pre or {}
    lai = pre.get("local_ai") or {}
    big = lai.get("big") or []
    small = lai.get("small_loaded") or []
    procs = pre.get("ai_procs") or []
    strata_procs = [p for p in procs if p.get("kind") == "strata"]
    ollama_procs = [p for p in procs if p.get("kind") == "ollama"]
    other_procs = [p for p in procs if p.get("kind") == "other"]
    strata_loaded = any(bool(i.get("loaded")) for i in big)
    strata_running = bool(big) or bool(strata_procs)
    ollama_running = bool(small) or bool(ollama_procs)
    model = ""
    for i in big:
        if i.get("model"):
            model = str(i.get("model"))
            break
    return {
        "strata_running": strata_running,
        "strata_loaded": strata_loaded,
        "strata_proc_count": len(strata_procs),
        "ollama_running": ollama_running,
        "other_ai_count": len(other_procs),
        "any_ai_running": strata_running or ollama_running or bool(other_procs),
        "model": model,
    }


# --------------------------------------------------------------------------
# 引擎
# --------------------------------------------------------------------------
class Engine:
    def __init__(self) -> None:
        self.active: bool = False
        self.session: Optional[dict] = None
        self.report: Optional[dict] = None
        self.last_restore: Optional[dict] = None
        self.recovered: dict = {"count": 0, "failed": 0}
        self.ai_recovering: bool = False
        self.privileges: dict = {}
        try:
            self.privileges = winmem.enable_privileges()
        except Exception as exc:
            log(f"enable privileges failed: {exc}")
        try:
            self.recovered = self.recover_pending_state()
        except Exception as exc:
            log(f"recover pending state failed: {exc}")

    # ---------- 状态持久化 ----------
    def _write_state(self, session: Optional[dict] = None) -> None:
        sess = session if session is not None else self.session
        if not sess:
            return
        _atomic_write_json(STATE_FILE, sess)

    def _clear_state(self) -> None:
        try:
            if STATE_FILE.exists():
                STATE_FILE.unlink()
        except Exception as exc:
            log(f"clear state failed: {exc}")

    def _load_state(self) -> Optional[dict]:
        try:
            if not STATE_FILE.exists():
                return None
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("active"):
                return raw
        except Exception as exc:
            log(f"load state failed: {exc}")
        return None

    # ---------- 启动时恢复上次异常退出遗留的挂起 ----------
    def recover_pending_state(self) -> dict:
        sess = self._load_state()
        if not sess:
            return {"count": 0, "failed": 0}
        log("found pending state, recovering")
        resumed, failed = 0, 0
        entries = (
            list(sess.get("stata", []))
            + list(sess.get("others", []))
            + list(sess.get("ai_procs", []))
        )
        for e in entries:
            if not e.get("suspended"):
                continue
            pid, ct = int(e.get("pid", 0)), e.get("create_time")
            if not _alive_same(pid, ct):
                e["suspended"] = False
                e["gone"] = True
                continue
            if winmem.resume_process(pid, ct):
                e["suspended"] = False
                e["resumed_at"] = time.time()
                resumed += 1
            else:
                failed += 1
        if resumed:
            time.sleep(0.15)
        for e in entries:
            if not e.get("suspended"):
                try:
                    winmem.restore_windows(e.get("windows") or [])
                except Exception:
                    pass
        ai_todo = localai.needs_reload(sess.get("local_ai"))
        if failed:
            sess["active"] = True
            self.session = sess
            self.active = True
            self._write_state(sess)
        elif ai_todo["big"] or ai_todo["small"]:
            # 程序都已恢复，但上次暂卸的本地 AI 模型还没重载：后台重载，完成后清状态
            self.session = sess
            self.ai_recovering = True
            try:
                threading.Thread(target=self._recover_ai_reload, args=(sess,), name="ai-reload", daemon=True).start()
                log("auto recovery: local ai reload scheduled in background")
            except Exception as exc:
                self.ai_recovering = False
                self._clear_state()
                log(f"auto recovery: schedule local ai reload failed: {exc}")
        else:
            self._clear_state()
        if resumed:
            log(f"auto recovered {resumed} suspended process(es), failed={failed}")
        return {"count": resumed, "failed": failed}

    def _recover_ai_reload(self, sess: dict) -> None:
        try:
            saved = sess.get("local_ai") or {}
            todo = localai.needs_reload(saved)
            if todo["big"] or todo["small"]:
                res = localai.reload(todo, timeout=600.0)
                log(
                    "auto recovery local ai reload: ok=%s big=%s"
                    % (
                        res.get("ok"),
                        [(e.get("port"), e.get("ok"), e.get("seconds"), e.get("error")) for e in res.get("big", [])],
                    )
                )
                if res.get("ok"):
                    self._clear_state()
                else:
                    log("auto recovery local ai reload failed; state kept for next launch")
                    return
            else:
                self._clear_state()
        except Exception as exc:
            log(f"auto recovery local ai reload error: {exc}")
        finally:
            self.ai_recovering = False
            self.session = None

    # ---------- 预检 ----------
    def precheck(self) -> dict:
        try:
            ai = localai.status()
        except Exception:
            ai = {"big_loaded": False, "big": [], "small_loaded": []}
        return {
            "stata": discover_stata(),
            "apps": list_background_apps(),
            "trim": list_trim_candidates(6),
            "ai_procs": discover_local_ai_processes(),
            "admin": winmem.is_admin(),
            "local_ai": ai,
        }

    # ---------- 开始（标准 / AI 让路 / 深度） ----------
    def start(self, deep_pause: Optional[bool] = None, mode: Optional[str] = None) -> dict:
        if self.active and self.session:
            return self.report or {}
        if mode not in MODE_VALUES:
            mode = MODE_DEEP if deep_pause else MODE_STANDARD
        deep_pause = (mode == MODE_DEEP)
        ai_only = (mode == MODE_AI)
        use_ai = mode in (MODE_AI, MODE_DEEP)
        started_at = time.time()
        before_mem = winmem.get_memory_status()
        before_vram = winmem.query_vram()
        session: dict = {
            "active": True,
            "started_at": started_at,
            "mode": mode,
            "deep_pause": bool(deep_pause),
            "stata": [],
            "others": [],
            "ai_procs": [],
            "explorer": [],
            "trim_all": {},
            "before_mem": before_mem,
            "before_vram": before_vram,
            "system_cleanup": {},
            "report": None,
        }
        self.session = session
        self.active = True
        self._write_state(session)
        log(f"start mode={mode} before_avail={before_mem['avail_mb']}MB vram={(before_vram or {}).get('used_mb')}")

        try:
            # 0) AI 让路 / 深度：暂卸本地 AI 模型（本机显存/内存第一大户）
            #    先写计划再卸载：就算助手此刻崩溃，下次启动也会自动重载模型
            if use_ai:
                try:
                    plan = localai.snapshot()
                    if plan["big"] or plan["small"]:
                        plan["planned"] = True
                        session["local_ai"] = plan
                        self._write_state(session)
                        log(
                            "local ai unload plan: big=%s small=%s"
                            % (
                                [(e.get("port"), e.get("model")) for e in plan["big"]],
                                [e.get("model") for e in plan["small"]],
                            )
                        )
                        localai.unload(plan)
                        v_ai = winmem.query_vram()
                        plan["vram_after_mb"] = v_ai["used_mb"] if v_ai else None
                        self._write_state(session)
                        log(
                            "local ai unload done: big=%s small=%s vram_after=%s"
                            % (
                                [(e.get("port"), e.get("ok"), e.get("error")) for e in plan["big"]],
                                [(e.get("model"), e.get("ok")) for e in plan["small"]],
                                plan.get("vram_after_mb"),
                            )
                        )
                    else:
                        log("local ai: nothing resident to unload")
                except Exception as exc:
                    log(f"local ai unload error: {exc}")

            # AI 让路模式：只处理本地 AI 其余进程，然后直接收官；
            # 不冻结 Stata、不冻结其他带窗口软件、不做全局回收与系统级清理
            if ai_only:
                return self._start_ai_only(session, before_mem, before_vram, started_at)

            # 1) Stata：先最小化窗口，再挂起并回收工作集
            for st in discover_stata():
                pid, ct = int(st["pid"]), st["create_time"]
                if not _alive_same(pid, ct):
                    continue
                entry = {
                    "kind": "stata",
                    "pid": pid,
                    "create_time": ct,
                    "name": st["name"],
                    "display": st["display"],
                    "title": st.get("display", ""),
                    "ws_before": winmem.get_process_working_set(pid, ct),
                    "ws_after": 0.0,
                    "suspended": False,
                    "trimmed": False,
                    "windows": winmem.windows_of_pid(pid),
                }
                minimized = winmem.minimize_windows(entry["windows"])
                if minimized:
                    time.sleep(0.16)
                if _alive_same(pid, ct):
                    ok_suspend = winmem.suspend_process(pid, ct)
                    entry["suspended"] = ok_suspend
                    if not ok_suspend:
                        log(f"stata suspend failed pid={pid}")
                    entry["trimmed"] = winmem.trim_process(pid, ct)
                    time.sleep(0.05)
                    entry["ws_after"] = winmem.get_process_working_set(pid, ct)
                else:
                    entry["gone"] = True
                session["stata"].append(entry)
                self._write_state(session)
                log(f"stata pid={pid} ws {entry['ws_before']:.0f}->{entry['ws_after']:.0f}MB suspended={entry['suspended']}")

            # 2) 其他后台窗口程序：始终回收工作集；开启深度暂停时同时最小化并挂起
            for app in list_background_apps():
                pid, ct = int(app["pid"]), app["create_time"]
                if not _alive_same(pid, ct):
                    continue
                entry = {
                    "kind": "other",
                    "pid": pid,
                    "create_time": ct,
                    "name": app["name"],
                    "display": app["display"],
                    "title": app.get("title", ""),
                    "ws_before": app["ws_mb"],
                    "ws_after": 0.0,
                    "suspended": False,
                    "trimmed": False,
                    "windows": app["windows"],
                }
                if deep_pause:
                    changed = winmem.minimize_windows(entry["windows"])
                    if changed:
                        time.sleep(0.06)
                    if _alive_same(pid, ct):
                        ok_suspend = winmem.suspend_process(pid, ct)
                        entry["suspended"] = ok_suspend
                        if not ok_suspend:
                            log(f"other suspend failed {entry['display']} pid={pid}")
                if _alive_same(pid, ct):
                    entry["trimmed"] = winmem.trim_process(pid, ct)
                    entry["ws_after"] = winmem.get_process_working_set(pid, ct)
                else:
                    entry["gone"] = True
                session["others"].append(entry)
                self._write_state(session)

            # 3) 其余所有进程（含无窗口的后台程序、本地 AI 服务、浏览器子进程等）回收工作集
            already = {int(e["pid"]) for e in session["stata"]} | {int(e["pid"]) for e in session["others"]}
            trim_all = trim_all_processes(exclude_pids=already)
            session["trim_all"] = {
                "total_saved_mb": trim_all["total_saved_mb"],
                "count": trim_all["count"],
                "attempted": trim_all["attempted"],
                "failed": trim_all["failed"],
                "records": trim_all["records"][:20],
            }
            log(f"trim_all saved={trim_all['total_saved_mb']}MB count={trim_all['count']} attempted={trim_all['attempted']} failed={trim_all['failed']}")

            # 4) 系统级回收：清工作集 → 写回修改页 → 清待机列表 → 清文件缓存（管理员）
            sys_clean = winmem.reclaim_system_memory(passes=2)
            session["system_cleanup"] = sys_clean
            log(f"system cleanup {sys_clean}")

            # 5) 回收助手自身工作集；管理员再补一次“清全部工作集 + 写回修改页”，
            #    紧接着读数（避免程序把页面很快换回来，读数偏低）
            winmem.trim_current_process()
            if sys_clean.get("admin"):
                try:
                    # 再压一轮：清工作集 → 写回修改页 → 清待机列表 → 清文件缓存 → 回收自身
                    winmem.reclaim_system_memory(passes=1)
                except Exception as exc:
                    log(f"final reclaim pass failed: {exc}")
                winmem.trim_current_process()
            after_mem = winmem.get_memory_status()
            deadline = time.time() + 1.8
            stable = 0
            while time.time() < deadline:
                time.sleep(0.16)
                cur = winmem.get_memory_status()
                if cur["avail_mb"] > after_mem["avail_mb"] + 8:
                    after_mem = cur
                    stable = 0
                else:
                    if cur["avail_mb"] >= after_mem["avail_mb"]:
                        after_mem = cur
                    stable += 1
                    if stable >= 3 and time.time() > started_at + 0.5:
                        break
            after_vram = winmem.query_vram()

            stata_entries = session["stata"]
            other_entries = session["others"]
            explorer_saved = float(trim_all.get("explorer_saved_mb", 0) or 0)
            all_saved = float(trim_all.get("total_saved_mb", 0) or 0)

            def _saved(items: list[dict]) -> float:
                return sum(max(0.0, float(e.get("ws_before", 0)) - float(e.get("ws_after", 0))) for e in items)

            freed_avail = after_mem["avail_mb"] - before_mem["avail_mb"]
            stata_saved = _saved(stata_entries)
            others_saved = _saved(other_entries)
            others_paused = sum(1 for e in other_entries if e.get("suspended"))
            stata_suspended = sum(1 for e in stata_entries if e.get("suspended"))
            vram_delta = None
            if before_vram and after_vram:
                vram_delta = round(before_vram["used_mb"] - after_vram["used_mb"], 1)
            ai_plan = session.get("local_ai")
            local_ai_report = _local_ai_report(ai_plan)

            report = {
                "ok": True,
                "started_at": started_at,
                "mode": mode,
                "deep_pause": bool(deep_pause),
                "before_mem": before_mem,
                "after_mem": after_mem,
                "before_vram": before_vram,
                "after_vram": after_vram,
                "freed_avail_mb": round(freed_avail, 1),
                "trimmed_ws_mb": round(stata_saved + others_saved + all_saved, 1),
                "stata_saved_mb": round(stata_saved, 1),
                "others_saved_mb": round(others_saved, 1),
                "all_procs_saved_mb": round(all_saved, 1),
                "all_procs_trimmed_count": int(trim_all.get("count", 0) or 0),
                "explorer_saved_mb": round(explorer_saved, 1),
                "top_trimmed": [
                    {"display": r["display"], "saved_mb": r["saved_mb"]}
                    for r in trim_all.get("records", [])[:6]
                ],
                "stata_count": len(stata_entries),
                "stata_suspended_count": stata_suspended,
                "stata_ws_before_mb": round(sum(e.get("ws_before", 0) for e in stata_entries), 1),
                "stata_ws_after_mb": round(sum(e.get("ws_after", 0) for e in stata_entries), 1),
                "others_count": len(other_entries),
                "others_paused_count": others_paused,
                "others_trimmed_count": sum(1 for e in other_entries if e.get("trimmed")),
                "others": [
                    {"display": e["display"], "ws_before": round(e["ws_before"], 1), "ws_after": round(e["ws_after"], 1), "paused": e["suspended"]}
                    for e in other_entries
                ],
                "vram_delta_mb": vram_delta,
                "local_ai": local_ai_report,
                "system_cleanup": sys_clean,
                "admin": bool(sys_clean.get("admin")),
            }
            session["report"] = report
            self.report = report
            self._write_state(session)
            log(
                f"start done used={after_mem.get('used_mb')}MB avail={after_mem.get('avail_mb')}MB freed_avail={report['freed_avail_mb']}MB "
                f"ws_saved={report['trimmed_ws_mb']}MB stata={len(stata_entries)}({stata_suspended}) "
                f"others={len(other_entries)}({others_paused}) all_procs={report['all_procs_saved_mb']}MB/{report['all_procs_trimmed_count']} "
                f"vram={(before_vram or {}).get('used_mb')}->{(after_vram or {}).get('used_mb')} delta={vram_delta} "
                f"ai_unloaded={[e['model'] for e in (local_ai_report or {}).get('big', []) if e['ok']]}"
            )
            return report
        except Exception:
            log("start failed, rolling back")
            try:
                self.restore()
            except Exception as exc:
                log(f"rollback failed: {exc}")
            raise

    # ---------- AI 让路模式：只释放本地 AI 的显存与内存 ----------
    def _start_ai_only(self, session: dict, before_mem: dict, before_vram: Optional[dict], started_at: float) -> dict:
        """模型已暂卸后调用：回收本地 AI 进程工作集，挂起无法卸载的其他本地大模型进程。

        不冻结 Stata、不冻结任何其他带窗口软件、不做全局工作集回收与系统级清理，
        因此让路期间浏览器、聊天工具等照常使用。
        """
        log("ai-only: handling local AI processes (other apps untouched)")
        for proc in discover_local_ai_processes():
            pid, ct = int(proc["pid"]), proc["create_time"]
            if not _alive_same(pid, ct):
                continue
            entry = {
                "kind": "ai",
                "pid": pid,
                "create_time": ct,
                "name": proc["name"],
                "display": proc["display"],
                "ai_kind": proc["kind"],
                "title": "",
                "ws_before": float(proc["ws_mb"] or 0),
                "ws_after": 0.0,
                "suspended": False,
                "trimmed": False,
                "windows": [],
            }
            if _alive_same(pid, ct):
                entry["trimmed"] = winmem.trim_process(pid, ct)
                if proc.get("suspend"):
                    ok_suspend = winmem.suspend_process(pid, ct)
                    entry["suspended"] = ok_suspend
                    if not ok_suspend:
                        log(f"ai proc suspend failed {entry['display']} pid={pid}")
                    time.sleep(0.03)
                entry["ws_after"] = winmem.get_process_working_set(pid, ct)
            session["ai_procs"].append(entry)
            self._write_state(session)
            log(
                f"ai proc {entry['display']} pid={pid} kind={proc['kind']} "
                f"ws {entry['ws_before']:.0f}->{entry['ws_after']:.0f}MB suspended={entry['suspended']}"
            )

        # 等模型卸载后的内存页面回收稳定一小会儿
        time.sleep(0.5)
        after_mem = winmem.get_memory_status()
        deadline = time.time() + 1.2
        while time.time() < deadline:
            time.sleep(0.15)
            cur = winmem.get_memory_status()
            if cur["avail_mb"] > after_mem["avail_mb"] + 8:
                after_mem = cur
            else:
                break
        after_vram = winmem.query_vram()

        ai_entries = session.get("ai_procs") or []
        ai_saved = sum(max(0.0, float(e.get("ws_before", 0)) - float(e.get("ws_after", 0))) for e in ai_entries)
        ai_paused = sum(1 for e in ai_entries if e.get("suspended"))
        freed_avail = after_mem["avail_mb"] - before_mem["avail_mb"]
        vram_delta = None
        if before_vram and after_vram:
            vram_delta = round(before_vram["used_mb"] - after_vram["used_mb"], 1)
        local_ai_report = _local_ai_report(session.get("local_ai"))
        top_ai = sorted(
            ai_entries, key=lambda x: float(x.get("ws_before", 0)) - float(x.get("ws_after", 0)), reverse=True
        )

        report = {
            "ok": True,
            "started_at": started_at,
            "mode": MODE_AI,
            "deep_pause": False,
            "before_mem": before_mem,
            "after_mem": after_mem,
            "before_vram": before_vram,
            "after_vram": after_vram,
            "freed_avail_mb": round(freed_avail, 1),
            "trimmed_ws_mb": round(ai_saved, 1),
            "stata_saved_mb": 0.0,
            "others_saved_mb": round(ai_saved, 1),
            "all_procs_saved_mb": 0.0,
            "all_procs_trimmed_count": 0,
            "explorer_saved_mb": 0.0,
            "top_trimmed": [
                {"display": r["display"], "saved_mb": round(max(0.0, float(r["ws_before"]) - float(r["ws_after"])), 1)}
                for r in top_ai[:6]
            ],
            "stata_count": 0,
            "stata_suspended_count": 0,
            "stata_ws_before_mb": 0.0,
            "stata_ws_after_mb": 0.0,
            "others_count": 0,
            "others_paused_count": 0,
            "others_trimmed_count": 0,
            "others": [],
            "ai_processes": [
                {
                    "display": e["display"],
                    "ai_kind": e.get("ai_kind", ""),
                    "ws_before": round(float(e.get("ws_before", 0)), 1),
                    "ws_after": round(float(e.get("ws_after", 0)), 1),
                    "paused": bool(e.get("suspended")),
                }
                for e in ai_entries
            ],
            "ai_procs_count": len(ai_entries),
            "ai_procs_saved_mb": round(ai_saved, 1),
            "ai_procs_paused_count": ai_paused,
            "vram_delta_mb": vram_delta,
            "local_ai": local_ai_report,
            "system_cleanup": {},
            "admin": winmem.is_admin(),
        }
        session["report"] = report
        self.report = report
        self._write_state(session)
        log(
            f"start done mode={MODE_AI} used={after_mem.get('used_mb')}MB avail={after_mem.get('avail_mb')}MB "
            f"freed_avail={report['freed_avail_mb']}MB ai_procs={len(ai_entries)}({ai_paused}) "
            f"ai_ws_saved={report['ai_procs_saved_mb']}MB "
            f"vram={(before_vram or {}).get('used_mb')}->{(after_vram or {}).get('used_mb')} delta={vram_delta} "
            f"ai_unloaded={[e['model'] for e in (local_ai_report or {}).get('big', []) if e['ok']]}"
        )
        return report

    # ---------- 恢复 ----------
    def restore(self) -> dict:
        session = self.session or self._load_state()
        if not session:
            self.active = False
            self.session = None
            return {"ok": True, "resumed_count": 0, "failed_count": 0, "windows_restored": 0, "duration_sec": 0, "previous": self.report}

        restored_at = time.time()
        started_at = float(session.get("started_at") or restored_at)
        entries = (
            list(session.get("stata", []))
            + list(session.get("others", []))
            + list(session.get("ai_procs", []))
        )
        resumed, failed = 0, 0
        stata_resumed, other_resumed, ai_resumed = 0, 0, 0
        for e in entries:
            if not e.get("suspended"):
                continue
            pid, ct = int(e.get("pid", 0)), e.get("create_time")
            if not _alive_same(pid, ct):
                e["suspended"] = False
                e["gone"] = True
                continue
            if winmem.resume_process(pid, ct):
                e["suspended"] = False
                e["resumed_at"] = time.time()
                resumed += 1
                if e.get("kind") == "stata":
                    stata_resumed += 1
                elif e.get("kind") == "ai":
                    ai_resumed += 1
                else:
                    other_resumed += 1
            else:
                failed += 1
                log(f"resume failed pid={pid} {e.get('display')}")
        if resumed:
            time.sleep(0.16)
        windows_restored = 0
        for e in entries:
            if e.get("suspended"):
                continue
            try:
                windows_restored += winmem.restore_windows(e.get("windows") or [])
            except Exception as exc:
                log(f"restore windows failed for {e.get('display')}: {exc}")

        previous = session.get("report") or self.report

        # 本地 AI 模型：程序和窗口先恢复，再把它重新加载回来（Strata 约 40 秒）
        ai_reload = None
        saved_ai = session.get("local_ai") or {}
        ai_todo = localai.needs_reload(saved_ai)
        if ai_todo["big"] or ai_todo["small"]:
            log(
                "local ai reload start: big=%s small=%s"
                % (
                    [(e.get("port"), e.get("model")) for e in ai_todo["big"]],
                    [e.get("model") for e in ai_todo["small"]],
                )
            )
            try:
                ai_reload = localai.reload(ai_todo, timeout=600.0)
            except Exception as exc:
                ai_reload = {"ok": False, "big": [], "small": [], "error": str(exc)[:160]}
            log(
                "local ai reload done: ok=%s big=%s small=%s"
                % (
                    ai_reload.get("ok"),
                    [(e.get("port"), e.get("ok"), e.get("seconds"), e.get("error")) for e in ai_reload.get("big", [])],
                    [(e.get("model"), e.get("ok")) for e in ai_reload.get("small", [])],
                )
            )

        report = {
            "ok": failed == 0,
            "restored_at": restored_at,
            "duration_sec": max(0.0, restored_at - started_at),
            "resumed_count": resumed,
            "stata_resumed": stata_resumed,
            "other_resumed": other_resumed,
            "ai_resumed": ai_resumed,
            "failed_count": failed,
            "windows_restored": windows_restored,
            "ai_reload": ai_reload,
            "previous": previous,
        }
        if failed:
            # 仍有进程没恢复，保留状态与 active，方便再次点击重试
            self.session = session
            self.active = True
            self._write_state(session)
            log(f"restore partial: resumed={resumed} failed={failed}")
            return report

        self.session = None
        self.active = False
        self._clear_state()
        self.last_restore = report
        self.report = previous
        log(f"restore done resumed={resumed} windows={windows_restored} duration={report['duration_sec']:.0f}s")
        return report
