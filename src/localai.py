# -*- coding: utf-8 -*-
"""本地 AI 模型（Strata 大模型 / Ollama 小模型）的暂卸与重载。

只在“深度模式”用到：本机显存和内存最大的占用者是本地 AI 模型
（Strata 引擎约 6 GB 显存 + 20 GB 内存）。深度模式开始时调用
Strata 的 /v1/unload 让模型把显存和内存都还回来，恢复时再 /v1/load
重新加载（约 40 秒）。所有请求都只发往本机环回地址；实例端口和
api_key 从 %USERPROFILE%\\.strata\\data\\native-instances\\*.json 读取，
凭据不会写入日志或界面。
"""
from __future__ import annotations

import glob
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path


# --------------------------------------------------------------------------
# 配置与最基础的 HTTP
# --------------------------------------------------------------------------
def instances_glob() -> str:
    override = os.environ.get("SGB_STRATA_DIR")
    if override:
        return os.path.join(override, "*.json")
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return os.path.join(home, ".strata", "data", "native-instances", "*.json")


def ollama_base() -> str:
    return (os.environ.get("SGB_OLLAMA_BASE") or "http://127.0.0.1:11434").rstrip("/")


def _auth(key: str) -> dict:
    return {"Authorization": "Bearer " + str(key), "x-api-key": str(key)}


def _request(url: str, method: str = "GET", body=None, headers: dict | None = None, timeout: float = 5.0):
    """返回 (status, json)；非 2xx 抛 HTTPError，连不上抛其它异常。"""
    data = None
    if method == "POST":
        data = json.dumps(body if body is not None else {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            payload = {}
        return resp.status, payload


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read(4096)
        data = json.loads(raw.decode("utf-8", "replace"))
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or exc.code)[:160]
        if err:
            return str(err)[:160]
        if data.get("status"):
            return str(data["status"])[:160]
    except Exception:
        pass
    return f"HTTP {getattr(exc, 'code', '?')}"


# --------------------------------------------------------------------------
# 发现实例
# --------------------------------------------------------------------------
def _read_instances() -> list[dict]:
    """读取本机 Strata 实例配置（不探测）。同一端口只保留最新一份。"""
    out: list[dict] = []
    try:
        files = sorted(glob.glob(instances_glob()), key=os.path.getmtime, reverse=True)
    except Exception:
        return out
    seen: set[tuple[str, int]] = set()
    for fp in files:
        try:
            data = json.loads(Path(fp).read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        key = data.get("api_key")
        try:
            port = int(data.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if not key or port <= 0:
            continue
        host = str(data.get("host") or "127.0.0.1")
        if (host, port) in seen:
            continue
        seen.add((host, port))
        out.append(
            {
                "file": os.path.basename(fp),
                "host": host,
                "port": port,
                "api_key": str(key),
                "model_name": str(data.get("model_name") or ""),
            }
        )
    return out


def discover(probe_timeout: float = 1.5) -> list[dict]:
    """返回此刻在线、能读健康状态的 Strata 实例（含 loaded / model）。"""
    live: list[dict] = []
    for inst in _read_instances():
        try:
            _, body = _request(
                f"http://{inst['host']}:{inst['port']}/health",
                headers=_auth(inst["api_key"]),
                timeout=probe_timeout,
            )
        except Exception:
            continue
        if not isinstance(body, dict) or "loaded" not in body:
            continue
        item = dict(inst)
        item["loaded"] = bool(body.get("loaded"))
        item["model"] = str(body.get("model") or inst.get("model_name") or "")
        live.append(item)
    return live


def ollama_loaded(timeout: float = 1.5) -> list[str]:
    """Ollama 里此刻常驻的模型名；Ollama 没运行就返回空。"""
    try:
        _, body = _request(ollama_base() + "/api/ps", timeout=timeout)
    except Exception:
        return []
    models = body.get("models") if isinstance(body, dict) else None
    names: list[str] = []
    for m in models or []:
        if isinstance(m, dict):
            n = m.get("name") or m.get("model")
            if n:
                names.append(str(n))
    return names


def status() -> dict:
    """预检用：本地 AI 模型当前是否占着显存。"""
    big = [
        {"model": i["model"], "port": i["port"], "loaded": i["loaded"]}
        for i in discover()
    ]
    small = ollama_loaded()
    return {
        "big_loaded": any(i["loaded"] for i in big),
        "big": big,
        "small_loaded": small,
    }


# --------------------------------------------------------------------------
# 计划 / 卸载 / 重载
# --------------------------------------------------------------------------
def snapshot() -> dict:
    """深度模式开始前：记录将要暂卸哪些模型（写进 state.json，崩溃也能补救）。"""
    big = [
        {"port": i["port"], "model": i["model"], "pending": True, "ok": False}
        for i in discover()
        if i.get("loaded")
    ]
    small = [{"model": m, "pending": True, "ok": False} for m in ollama_loaded()]
    return {"big": big, "small": small}


def needs_reload(saved: dict | None) -> dict:
    """从会话记录里挑出“已暂卸或暂卸到一半”的条目，用于恢复/崩溃补救。"""
    saved = saved or {}
    big = [e for e in (saved.get("big") or []) if isinstance(e, dict) and (e.get("ok") or e.get("pending"))]
    small = [e for e in (saved.get("small") or []) if isinstance(e, dict) and (e.get("ok") or e.get("pending"))]
    return {"big": big, "small": small}


def pending(saved: dict | None) -> bool:
    # 条目在卸载前就以 pending=True 写盘，所以只看条目本身即可判断是否需要重载
    todo = needs_reload(saved)
    return bool(todo["big"] or todo["small"])


def _instance_for_port(port) -> dict | None:
    try:
        port = int(port or 0)
    except (TypeError, ValueError):
        port = 0
    for inst in _read_instances():
        if inst["port"] == port:
            return inst
    return None


def _wait_loaded(host: str, port: int, key: str, want: bool, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            _, body = _request(f"http://{host}:{port}/health", headers=_auth(key), timeout=1.5)
            if isinstance(body, dict) and bool(body.get("loaded")) == want:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


BUSY_WAIT_UNLOAD = float(os.environ.get("SGB_BUSY_WAIT_UNLOAD", "45.0"))
BUSY_WAIT_RELOAD = float(os.environ.get("SGB_BUSY_WAIT_RELOAD", "90.0"))


def _unload_one(inst: dict, busy_wait: float | None = None) -> tuple[bool, str | None]:
    """让一个 Strata 实例卸载模型；返回 (ok, error)。正忙时每 3 秒重试，最多等 busy_wait 秒。"""
    url = f"http://{inst['host']}:{inst['port']}/v1/unload"
    busy_wait = BUSY_WAIT_UNLOAD if busy_wait is None else busy_wait
    deadline = time.time() + busy_wait
    while True:
        busy = False
        try:
            code, body = _request(url, method="POST", body={}, headers=_auth(inst["api_key"]), timeout=60.0)
            status = str(body.get("status") or "") if isinstance(body, dict) else ""
            if code == 200 and (body.get("loaded") is False or status in ("unloaded", "unloading", "ok", "not loaded")):
                _wait_loaded(inst["host"], inst["port"], inst["api_key"], want=False, timeout=15.0)
                return True, None
            if status == "busy" or code == 409 or _is_busy_error(status):
                busy = True
            else:
                return False, (status or f"HTTP {code}")[:120]
        except urllib.error.HTTPError as exc:
            detail = _http_error_detail(exc)
            if exc.code == 409 or _is_busy_error(detail):
                busy = True
            else:
                return False, detail
        except Exception as exc:
            return False, str(exc)[:120]
        if not busy or time.time() >= deadline:
            return False, "busy"
        time.sleep(3.0)


def _load_one(inst: dict, timeout: float) -> tuple[bool, str | None]:
    url = f"http://{inst['host']}:{inst['port']}/v1/load"
    try:
        code, body = _request(url, method="POST", body={}, headers=_auth(inst["api_key"]), timeout=timeout)
    except urllib.error.HTTPError as exc:
        return False, _http_error_detail(exc)
    except Exception as exc:
        return False, str(exc)[:140]
    if code == 200 and bool(body.get("loaded", True)):
        _wait_loaded(inst["host"], inst["port"], inst["api_key"], want=True, timeout=20.0)
        return True, None
    status = body.get("status") if isinstance(body, dict) else None
    return False, str(status or f"HTTP {code}")[:120]


def unload(plan: dict) -> dict:
    """按 snapshot() 的计划卸载，原地更新 plan 里的每条 ok/error。"""
    for entry in plan.get("big") or []:
        inst = _instance_for_port(entry.get("port"))
        if inst is None:
            # 实例文件里已没有该端口：看看是否有别的在线实例还加载着模型
            live = [i for i in discover() if i.get("loaded")]
            inst = live[0] if live else None
        if inst is None:
            entry["pending"] = False
            entry["ok"] = False
            entry["error"] = "实例已不在"
            continue
        ok, err = _unload_one(inst)
        entry["pending"] = False
        entry["ok"] = ok
        entry["port"] = inst["port"]
        entry["model"] = entry.get("model") or inst.get("model") or inst.get("model_name") or ""
        if not ok:
            entry["error"] = err
        else:
            entry.pop("error", None)
    for entry in plan.get("small") or []:
        entry["pending"] = False
        try:
            code, _ = _request(
                ollama_base() + "/api/generate",
                method="POST",
                body={"model": entry.get("model"), "keep_alive": 0},
                timeout=30.0,
            )
            entry["ok"] = code == 200
        except Exception as exc:
            entry["ok"] = False
            entry["error"] = str(exc)[:120]
    return plan


def _is_busy_error(err: str | None) -> bool:
    """Strata 服务端暂时忙（有请求在跑或排队）导致的加载失败，值得等一等再试。"""
    text = str(err or "").lower()
    return any(k in text for k in ("running or queued", "busy", "queued", "loading", "in progress"))


def _load_with_retry(inst: dict, timeout: float, busy_wait: float | None = None) -> tuple[bool, str | None]:
    """加载模型：普通失败重试 1 次；服务端正忙时每 3 秒重试，最多等 busy_wait 秒。"""
    busy_wait = BUSY_WAIT_RELOAD if busy_wait is None else busy_wait
    ok, err = _load_one(inst, timeout)
    plain_retried = 0
    busy_deadline = time.time() + busy_wait
    while not ok:
        if _is_busy_error(err):
            if time.time() >= busy_deadline:
                break
            time.sleep(3.0)
        else:
            if plain_retried >= 1:
                break
            plain_retried += 1
            time.sleep(2.0)
        ok, err = _load_one(inst, timeout)
    return ok, err


def reload(todo: dict, timeout: float = 600.0) -> dict:
    """重新加载之前暂卸的模型。返回结果字典（ok 只取决于 Strata 大模型）。"""
    big_out: list[dict] = []
    small_out: list[dict] = []
    for entry in todo.get("big") or []:
        port, model = entry.get("port"), entry.get("model")
        inst = _instance_for_port(port)
        if inst is None:
            inst = next(iter(discover()), None)
        if inst is None:
            big_out.append({"port": port, "model": model, "ok": False, "seconds": 0.0, "error": "未找到 Strata 实例"})
            continue
        t0 = time.time()
        ok, err = _load_with_retry(inst, timeout)
        big_out.append(
            {
                "port": inst["port"],
                "model": model or inst.get("model_name") or "",
                "ok": ok,
                "seconds": round(time.time() - t0, 1),
                "error": err,
            }
        )
    for entry in todo.get("small") or []:
        name = entry.get("model")
        try:
            code, _ = _request(
                ollama_base() + "/api/generate",
                method="POST",
                body={"model": name, "prompt": "", "keep_alive": "30m"},
                timeout=180.0,
            )
            small_out.append({"model": name, "ok": code == 200})
        except Exception as exc:
            small_out.append({"model": name, "ok": False, "error": str(exc)[:120]})
    return {
        "ok": all(e["ok"] for e in big_out),
        "big": big_out,
        "small": small_out,
    }
