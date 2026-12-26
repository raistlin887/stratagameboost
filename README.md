# Strata 让路助手 (StrataGameBoost)

一个 Windows 桌面小工具：打游戏前一键把 **Strata 本地 AI 引擎**（约 6 GB 显存 + 20 GB 内存）以及 **Stata（统计软件）**、后台程序占用的**内存与显存**腾出来，再按一次全部恢复原样。只冻结/回收，不关闭程序，未保存内容不会丢失。

> A small Windows desktop utility: one click before gaming frees up **RAM and VRAM** held by the **Strata local AI engine** (~6 GB VRAM + ~20 GB RAM), **Stata**, and background apps; click again to restore everything. Processes are only frozen/trimmed, never closed — unsaved work is never lost.

[中文](#中文说明) · [English](#english)

---

## 中文说明

### 功能

- **一键让路**：冻结 Stata 及相关后台窗口程序，回收全部可访问进程的工作集，释放内存。
- **深度模式（可选）**：额外调用本机 **Strata** 本地 AI 引擎的 `/v1/unload` 暂卸大模型（示例模型 `qwen4-35b-a3b-compact`，约占 6 GB 显存 + 20 GB 内存），同时可暂卸 Ollama 小模型；恢复时自动 `/v1/load` 重载（约 40 秒）。实测显存 7.5 GB → 1.2 GB（释放约 6.2 GB），内存占用 22.4 GB → 8.5 GB。
- **系统级回收（管理员）**：清理全部工作集 → 写回修改页 → 清理待机列表 → 清除系统文件缓存，进一步把内存占用压低。
- **一键恢复**：程序回到原来的窗口位置，挂起的进程恢复运行，本地 AI 模型随后自动重载。
- **托盘常驻 + 全局热键**：`Ctrl+Alt+G` 随时让路/恢复；窗口操作后自动收进托盘。
- **崩溃自愈**：暂卸状态写入 `state.json`，程序意外退出后下次启动会自动把模型重新加载回去。
- 无 Stata 在运行时也可以只针对本地 AI 模型释放显存，界面会明确提示当前将要做什么。

### 界面与交互

| 场景 | 行为 |
|---|---|
| 检测到 Stata 在运行 | 冻结 Stata 与带窗口的后台程序，回收内存 |
| 未运行 Stata，但本地 AI 已加载且深度模式开启 | 不弹确认框，直接暂卸模型释放显存并回收后台 |
| 未运行 Stata，深度模式关闭 | 弹窗说明本次不会释放显存，提示先打开深度模式 |
| 模型正忙（正在生成） | 自动重试 3 次；仍忙则本次跳过暂卸并在界面如实提示 |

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
python tests/test_engine.py     # 引擎逻辑（含本地 AI 暂卸/重载的 6 个分支）
python tests/test_no_stata.py   # 进程名匹配与无 Stata 决策
python tests/ui_harness.py      # 界面自动化（普通模式）
set UI_DEEP=1 && python tests/ui_harness.py            # 深度模式
set UI_DEEP=1 && set UI_NO_STATA=1 && python tests/ui_harness.py   # 无 Stata 场景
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

### 说明与边界

- 命名：**Strata** 是本地 AI 引擎、显存占用的大头；**Stata** 是统计软件、内存冻结的对象。本项目原名 StataGameBoost，现更名为 StrataGameBoost，两者都会处理。
- 本地 AI 的卸载只针对内存中的模型实例，**不会删除模型文件**；请求全部发往 `127.0.0.1` 环回地址，`api_key` 不写入日志和界面。
- 显存只能通过模型自身的卸载接口释放，挂起进程或回收工作集对显存无效（这是本工具接入 `localai.py` 的原因）。
- Stata 本身几乎不占显存；显存大头通常来自本地 AI 模型或桌面合成器。
- 系统级回收（清待机列表、清文件缓存）需要管理员权限；非管理员时这部分会跳过，程序仍正常工作。

---

## English

### Features

- **One-click yield**: freezes Stata and windowed background apps, trims the working sets of all accessible processes to release RAM.
- **Deep mode (optional)**: calls the local **Strata** AI engine's `/v1/unload` to unload the large model (example: `qwen4-35b-a3b-compact`, ~6 GB VRAM + ~20 GB RAM) and can also unload small Ollama models. On restore it automatically calls `/v1/load` to reload (~40 s). Measured: VRAM 7.5 GB → 1.2 GB (~6.2 GB freed), RAM in use 22.4 GB → 8.5 GB.
- **System-level reclaim (admin)**: empty working sets → flush modified pages → purge standby list → clear system file cache, pushing RAM usage even lower.
- **One-click restore**: windows return to their original positions, suspended processes resume, and the local AI model reloads automatically.
- **Tray resident + global hotkey**: `Ctrl+Alt+G` toggles yield/restore anywhere; the window hides to tray after actions.
- **Crash recovery**: the unloaded state is persisted to `state.json`; if the app exits unexpectedly, the model is reloaded on the next launch.
- Works without Stata running too — it can free VRAM by unloading the local AI model alone, and the UI states clearly what it will do.

### Behavior

| Scenario | Action |
|---|---|
| Stata is running | Freezes Stata and windowed background apps, trims memory |
| Stata not running, local AI loaded, deep mode ON | No confirmation; unloads the model, frees VRAM, trims background |
| Stata not running, deep mode OFF | Dialog explains VRAM will not be freed and suggests enabling deep mode |
| Model is busy (generating) | Retries 3 times; if still busy, skips unloading and says so in the UI |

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
python tests/test_engine.py     # engine logic (including 6 local-AI unload/reload branches)
python tests/test_no_stata.py   # process-name matching and no-Stata prompt decisions
python tests/ui_harness.py      # UI automation (normal mode)
set UI_DEEP=1 && python tests/ui_harness.py            # deep mode
set UI_DEEP=1 && set UI_NO_STATA=1 && python tests/ui_harness.py   # no-Stata scenario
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

### Notes & limits

- Naming: **Strata** is the local AI engine and the main VRAM consumer; **Stata** is the statistics software whose processes get frozen. This project was originally StataGameBoost and is now renamed StrataGameBoost; it handles both.
- Unloading only targets the in-memory model instance; **model files are never deleted**. All requests go to `127.0.0.1` loopback, and the `api_key` is never written to logs or shown in the UI.
- VRAM can only be freed through the model's own unload endpoint; suspending processes or trimming working sets does not release VRAM (which is why `localai.py` exists).
- Stata itself uses almost no VRAM; the big VRAM consumers are usually local AI models or the desktop compositor.
- System-level reclaim (standby list, file cache) requires administrator rights; it is skipped under a normal user account and the app still works.
