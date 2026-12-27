# Strata 让路助手 (StrataGameBoost)

一个 Windows 桌面小工具：提供 **标准 / AI 让路 / 深度** 三档模式，一键把 **Strata 本地 AI 引擎**（约 6 GB 显存 + 20 GB 内存）以及 **Stata（统计软件）**、后台程序占用的**内存与显存**腾出来，再按一次全部恢复原样。只冻结/回收/暂卸，不关闭程序，未保存内容不会丢失。

> A small Windows desktop utility with three modes — **Standard / AI-pass / Deep** — that frees **RAM and VRAM** held by the **Strata local AI engine** (~6 GB VRAM + ~20 GB RAM), **Stata**, and background apps in one click; click again to restore. Processes are only frozen/trimmed/suspended, never closed — unsaved work is never lost.

[中文](#中文说明) · [English](#english)

---

## 中文说明

### 三档模式

| 档位 | 做什么 | 不碰什么 | 适用场景 |
|---|---|---|---|
| **标准** | 冻结 Stata 及带窗口的后台程序，回收全部可访问进程的工作集 | 本地 AI | 只用 Stata / 常规腾内存 |
| **AI 让路** | 通过 API 暂卸 Strata / Ollama 模型（显存 + 内存），并挂起、回收其他本地 AI 进程（LM Studio、llama-server、KoboldCpp、vLLM、ComfyUI 等） | **不冻结 Stata、浏览器、微信等任何其他软件**，不做系统级回收 | 一边让出显存/内存给游戏或别的任务，一边继续工作 |
| **深度** | 冻结 Stata 与带窗口后台 + 暂卸本地 AI 模型 + 回收全部工作集 + 系统级回收（管理员） | — | 打游戏前最大化释放内存与显存 |

- **一键恢复**：程序回到原来的窗口位置；AI 让路/深度模式会先恢复被挂起的本地 AI 进程，再自动 `/v1/load` 重载模型（约 40 秒；若服务端正忙会自动重试，最多等 90 秒）。
- **AI 让路实测数据**（Strata 本地 AI 运行中）：显存 7.6 GB → 1.5 GB（释放约 5.9 GB），系统可用内存 +7.4 GB；`stata_count=0 / others_count=0`，未冻结、未最小化任何 Stata、Chrome 等普通程序。
- **深度实测数据**：显存 7.5 GB → 1.2 GB（释放约 6.2 GB），内存占用 22.4 GB → 8.5 GB；管理员路径可压到 4.8 GB。
- **托盘常驻 + 全局热键**：`Ctrl+Alt+G` 随时让路/恢复；窗口操作后自动收进托盘；托盘菜单与提示文字随当前档位变化。
- **崩溃自愈**：暂卸/挂起状态写入 `state.json`，程序意外退出后下次启动会自动恢复被挂起的 AI 进程并重新加载模型。
- 模式选择保存在 `config.json`（`{"mode": "standard" | "ai_only" | "deep"}`），兼容旧版 `deep_pause` 布尔配置。

### 界面与交互

| 场景 | 行为 |
|---|---|
| AI 让路模式，检测到本地 AI 模型或进程 | 不弹确认框，直接暂卸模型、挂起并回收其他本地 AI 进程；全程不碰 Stata 与其他软件 |
| AI 让路模式，什么都没检测到 | 弹窗说明本次不会释放显存，确认后才进入 |
| 标准 / 深度模式，检测到 Stata 在运行 | 冻结 Stata 与带窗口的后台程序，回收内存（深度模式另暂卸本地 AI） |
| 标准 / 深度模式，未运行 Stata，但本地 AI 正占着显存 | 弹窗说明本次不会暂卸它（本次不会释放显存），提示把档位切到“AI 让路”；标题显示“当前为标准模式”，不再误写“未检测到 Stata” |
| 深度模式，未运行 Stata 但本地 AI 在运行 | 不弹确认框，直接暂卸模型释放显存并回收后台 |
| 待机卡片（含“已恢复原状”） | 实时显示 `当前 Strata 本地 AI：正在运行（模型已加载）` / `Stata 与 Strata 本地 AI 均在运行` / `当前 Stata / 本地 AI：未运行`，不再在 Strata 开着时显示“未运行” |
| 模型正忙（正在生成） | 暂卸/重载遇服务端排队时每 3 秒自动重试（暂卸最多等 45 秒、重载最多等 90 秒），超时则跳过并在界面如实提示 |

### 运行环境

- Windows 10/11 x64，Python 3.12
- 依赖：`customtkinter`、`Pillow`、`pystray`、`psutil`（测试用）
- 仅 `winmem.py` 中的系统级调用需要管理员权限；其余功能普通权限即可

```bash
pip install -r requirements.txt
python src/make_icon.py        # 生成 assets/app.ico 与 assets/app.png
python src/app.py              # 从源码启动
```

### 打包为单文件 exe

```bash
pyinstaller --noconfirm --clean --onefile --windowed --uac-admin ^
  --name StrataGameBoost --icon assets/app.ico --add-data "assets;assets" ^
  --paths src src/app.py
```

`--uac-admin` 会内嵌 `requireAdministrator` 清单，双击时弹 UAC；点“是”后系统级回收才会真正生效。

### 测试

```bash
python tests/test_engine.py     # 引擎逻辑（含本地 AI 暂卸/重载、AI 让路、挂起/恢复与崩溃补救）
python tests/test_no_stata.py   # 进程名匹配、无 Stata 决策、三档配置读写
python tests/ui_harness.py      # 界面自动化（标准模式）
set UI_DEEP=1 && python tests/ui_harness.py            # 深度模式
set UI_DEEP=1 && set UI_NO_STATA=1 && python tests/ui_harness.py   # 深度 + 无 Stata 场景
set UI_MODE=ai_only && python tests/ui_harness.py                  # AI 让路（有真实 Strata 时自动识别）
set UI_MODE=ai_only && set UI_NO_STATA=1 && python tests/ui_harness.py   # AI 让路 + 假本地 AI
```

测试使用 `tests/fake_localai.py` 在环回地址起假的 Strata / Ollama 服务，不会触碰真实的本地模型。`tests/screenshots/` 为验收截图（不入库）。

### 目录结构

```
src/
  app.py       桌面界面、托盘、全局热键
  engine.py    让路/恢复流程编排：进程冻结、回收、状态持久化、本地 AI 接入
  localai.py   Strata / Ollama 的发现、暂卸与重载（仅环回请求，凭据不入日志/界面）
  winmem.py    Windows 内存 API 封装（工作集、待机列表、文件缓存、NtSuspendProcess 等）
  make_icon.py 图标生成
tests/         单元测试、界面自动化、假本地 AI 服务、截图
tools/         截图与点击辅助脚本
```

### 环境变量（可选）

| 变量 | 作用 |
|---|---|
| `SGB_DATA_DIR` | 覆盖状态/配置/日志目录（默认 `%LOCALAPPDATA%\StrataGameBoost`，首次启动自动迁移旧目录 `StataGameBoost` 的配置） |
| `SGB_STRATA_DIR` | 覆盖 Strata 实例目录（默认 `%USERPROFILE%\.strata\data\native-instances`） |
| `SGB_OLLAMA_BASE` | 覆盖 Ollama 地址（默认 `http://127.0.0.1:11434`） |
| `SGB_EXTRA_STATA_PIDS` / `SGB_EXTRA_APP_PIDS` | 测试用：追加模拟的 Stata / 后台进程 |
| `SGB_AI_PIDS` | 测试用隔离：只把这些 PID（逗号分隔）当成本地 AI 进程，不触碰真实 Strata / Ollama |

### 说明与边界

- 命名：**Strata** 是本地 AI 引擎、显存占用的大头；**Stata** 是统计软件、内存冻结的对象。本项目原名 StataGameBoost，现更名为 StrataGameBoost，两者都会处理。
- 本地 AI 的卸载只针对内存中的模型实例，**不会删除模型文件**；请求全部发往 `127.0.0.1` 环回地址，`api_key` 不写入日志和界面。
- 显存只能通过模型自身的卸载接口释放，挂起进程或回收工作集对显存无效（这是本工具接入 `localai.py` 的原因）。AI 让路模式对能从 API 卸载的 Strata / Ollama 走卸载接口，对无法 API 卸载的其他本地 AI 进程则挂起 + 回收其工作集，恢复时再恢复运行。
- AI 让路只识别本地 AI 相关进程（Strata、Ollama、LM Studio、llama-server/llama.cpp、KoboldCpp、GPT4All、Jan、vLLM、SGLang、TGI、TabbyAPI、ComfyUI 等），不会动 Stata、浏览器、微信等普通软件。
- Stata 本身几乎不占显存；显存大头通常来自本地 AI 模型或桌面合成器。
- 系统级回收（清待机列表、清文件缓存）需要管理员权限；非管理员时这部分会跳过，程序仍正常工作。

---

## English

### Three modes

| Mode | What it does | What it leaves alone | When to use |
|---|---|---|---|
| **Standard** | Freezes Stata and windowed background apps, trims the working sets of all accessible processes | Local AI | Stata only / routine RAM freeing |
| **AI-pass** | Unloads Strata / Ollama models through their APIs (VRAM + RAM), and suspends + trims other local AI processes (LM Studio, llama-server, KoboldCpp, vLLM, ComfyUI, ...) | **Never freezes Stata, browsers, WeChat, or any other app**; no system-level reclaim | Free VRAM/RAM for a game or another task while you keep working |
| **Deep** | Freezes Stata + windowed background apps, unloads local AI models, trims all working sets, runs system-level reclaim (admin) | — | Maximum RAM + VRAM freed before gaming |

- **One-click restore**: windows return to their original positions; in AI-pass/Deep mode suspended local AI processes are resumed first, then the model is reloaded via `/v1/load` (~40 s; auto-retries while the server is busy, up to 90 s).
- **AI-pass measured** (Strata running): VRAM 7.6 GB → 1.5 GB (~5.9 GB freed), available RAM +7.4 GB; `stata_count=0 / others_count=0` — no Stata, Chrome or other normal app was frozen or minimized.
- **Deep measured**: VRAM 7.5 GB → 1.2 GB (~6.2 GB freed), RAM in use 22.4 GB → 8.5 GB; the admin path brings it down to 4.8 GB.
- **Tray resident + global hotkey**: `Ctrl+Alt+G` toggles yield/restore anywhere; the window hides to tray after actions; tray menu and texts follow the selected mode.
- **Crash recovery**: unloaded/suspended state is persisted to `state.json`; after an unexpected exit, the next launch resumes suspended AI processes and reloads the model.
- The selected mode is stored in `config.json` (`{"mode": "standard" | "ai_only" | "deep"}`), with backward compatibility for the old boolean `deep_pause`.

### Behavior

| Scenario | Action |
|---|---|
| AI-pass mode, local AI model or processes found | No confirmation; unloads models and suspends + trims other local AI processes; never touches Stata or other apps |
| AI-pass mode, nothing found | Dialog explains VRAM will not be freed; proceeds only after confirmation |
| Standard/Deep mode, Stata is running | Freezes Stata and windowed background apps, trims memory (Deep also unloads local AI) |
| Standard/Deep mode, no Stata but local AI holds VRAM | Dialog explains the model is not unloaded this time (no VRAM freed) and suggests switching to "AI-pass"; title says "标准模式" instead of "未检测到 Stata" |
| Deep mode, no Stata but local AI is running | No confirmation; unloads the model, frees VRAM, trims background |
| Idle card (incl. "restored") | Live status such as `当前 Strata 本地 AI：正在运行（模型已加载）` / `Stata 与 Strata 本地 AI 均在运行` / `当前 Stata / 本地 AI：未运行` — no longer reports "未运行" while Strata is open |
| Model is busy (generating) | Retries every 3 s while the server is busy (unload up to 45 s, reload up to 90 s); skips and reports honestly if still busy |

### Requirements

- Windows 10/11 x64, Python 3.12
- Dependencies: `customtkinter`, `Pillow`, `pystray`, `psutil` (tests)
- Only the system-level calls in `winmem.py` need administrator rights; everything else works as a normal user

```bash
pip install -r requirements.txt
python src/make_icon.py        # generates assets/app.ico and assets/app.png
python src/app.py              # run from source
```

### Build a single-file exe

```bash
pyinstaller --noconfirm --clean --onefile --windowed --uac-admin ^
  --name StrataGameBoost --icon assets/app.ico --add-data "assets;assets" ^
  --paths src src/app.py
```

`--uac-admin` embeds a `requireAdministrator` manifest, so Windows shows a UAC prompt on launch; system-level reclaim only takes effect after you click "Yes".

### Tests

```bash
python tests/test_engine.py     # engine logic (local-AI unload/reload, AI-pass, suspend/resume, crash recovery)
python tests/test_no_stata.py   # process-name matching, no-Stata decisions, 3-mode config
python tests/ui_harness.py      # UI automation (standard mode)
set UI_DEEP=1 && python tests/ui_harness.py            # deep mode
set UI_DEEP=1 && set UI_NO_STATA=1 && python tests/ui_harness.py   # deep + no Stata
set UI_MODE=ai_only && python tests/ui_harness.py                  # AI-pass (uses real Strata if present)
set UI_MODE=ai_only && set UI_NO_STATA=1 && python tests/ui_harness.py   # AI-pass + fake local AI
```

Tests spin up fake Strata / Ollama servers on loopback via `tests/fake_localai.py` and never touch the real local model. `tests/screenshots/` holds acceptance screenshots (not committed).

### Layout

```
src/
  app.py       desktop UI, tray icon, global hotkey
  engine.py    yield/restore orchestration: process freezing, trimming, state persistence, local AI hookup
  localai.py   Strata / Ollama discovery, unload and reload (loopback only; credentials never logged or shown)
  winmem.py    Windows memory API wrappers (working sets, standby list, file cache, NtSuspendProcess, ...)
  make_icon.py icon generator
tests/         unit tests, UI automation, fake local AI servers, screenshots
tools/         screenshot and click helpers
```

### Environment variables (optional)

| Variable | Purpose |
|---|---|
| `SGB_DATA_DIR` | Override state/config/log directory (default `%LOCALAPPDATA%\StrataGameBoost`; on first launch the config from the legacy `StataGameBoost` directory is migrated) |
| `SGB_STRATA_DIR` | Override Strata instance directory (default `%USERPROFILE%\.strata\data\native-instances`) |
| `SGB_OLLAMA_BASE` | Override Ollama base URL (default `http://127.0.0.1:11434`) |
| `SGB_EXTRA_STATA_PIDS` / `SGB_EXTRA_APP_PIDS` | Test-only: append simulated Stata / background processes |
| `SGB_AI_PIDS` | Test isolation: treat only these comma-separated PIDs as local AI processes, never touching real Strata / Ollama |

### Notes & limits

- Naming: **Strata** is the local AI engine and the main VRAM consumer; **Stata** is the statistics software whose processes get frozen. This project was originally StataGameBoost and is now renamed StrataGameBoost; it handles both.
- Unloading only targets the in-memory model instance; **model files are never deleted**. All requests go to `127.0.0.1` loopback, and the `api_key` is never written to logs or shown in the UI.
- VRAM can only be freed through the model's own unload endpoint; suspending processes or trimming working sets does not release VRAM (which is why `localai.py` exists). AI-pass mode unloads Strata / Ollama through their APIs and suspends + trims other local AI processes that cannot be unloaded via API, resuming them on restore.
- AI-pass mode only recognizes local-AI processes (Strata, Ollama, LM Studio, llama-server/llama.cpp, KoboldCpp, GPT4All, Jan, vLLM, SGLang, TGI, TabbyAPI, ComfyUI, ...); it never touches Stata, browsers, WeChat or other normal apps.
- Stata itself uses almost no VRAM; the big VRAM consumers are usually local AI models or the desktop compositor.
- System-level reclaim (standby list, file cache) requires administrator rights; it is skipped under a normal user account and the app still works.
