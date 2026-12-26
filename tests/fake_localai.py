# -*- coding: utf-8 -*-
"""测试用的假 Strata / Ollama 服务，模拟本地 AI 模型的健康检查、卸载与重载接口。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL = "qwen4-35b-a3b-compact"
SMALL = "qwen3.5:4b"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _handler(state: dict):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            self.close_connection = True

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:
                return {}

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                if state["key"] and self.headers.get("x-api-key") != state["key"]:
                    return self._json(401, {"error": "unauthorized"})
                return self._json(
                    200,
                    {
                        "status": "ok",
                        "service": "strata",
                        "model": MODEL,
                        "loaded": state["loaded"],
                        "max_context": 131072,
                    },
                )
            if path == "/api/ps":
                return self._json(200, {"models": [{"name": n} for n in state["small_loaded"]]})
            return self._json(404, {"message": "not found"})

        def do_POST(self):
            path = self.path.split("?")[0]
            if path.startswith("/v1/"):
                if state["key"] and self.headers.get("x-api-key") != state["key"]:
                    return self._json(401, {"error": {"message": "invalid proxy token"}})
                self._body()
                if path == "/v1/unload":
                    state["unload_calls"] += 1
                    if state["busy_unload"] > 0:
                        state["busy_unload"] -= 1
                        return self._json(409, {"status": "busy"})
                    time.sleep(state["unload_delay"])
                    state["loaded"] = False
                    return self._json(200, {"status": "unloaded", "loaded": False, "model": MODEL})
                if path == "/v1/load":
                    state["load_calls"] += 1
                    if state["fail_load"] > 0:
                        state["fail_load"] -= 1
                        return self._json(500, {"error": {"message": "load failed (fake)"}})
                    time.sleep(state["load_delay"])
                    state["loaded"] = True
                    return self._json(200, {"status": "loaded", "loaded": True, "model": MODEL})
                return self._json(404, {"error": "unknown"})
            if path == "/api/generate":
                body = self._body()
                name = str(body.get("model") or "")
                ka = body.get("keep_alive")
                if ka == 0:
                    state["small_loaded"] = [n for n in state["small_loaded"] if n != name]
                    state["small_unload_calls"] += 1
                else:
                    if name and name not in state["small_loaded"]:
                        state["small_loaded"].append(name)
                    state["small_load_calls"] += 1
                return self._json(200, {"model": name, "done": True})
            return self._json(404, {"message": "not found"})

    return H


class FakeLocalAI:
    """起一对假服务，并把假 Strata 实例文件写进 dir（配合 SGB_STRATA_DIR 使用）。"""

    def __init__(
        self,
        loaded: bool = True,
        small_loaded: list[str] | None = None,
        unload_delay: float = 0.1,
        load_delay: float = 0.4,
        busy_unload: int = 0,
        fail_load: int = 0,
        key: str = "fake-strata-key-0123456789",
    ) -> None:
        self.state = {
            "key": key,
            "loaded": bool(loaded),
            "small_loaded": list(small_loaded or []),
            "unload_delay": unload_delay,
            "load_delay": load_delay,
            "busy_unload": int(busy_unload),
            "fail_load": int(fail_load),
            "unload_calls": 0,
            "load_calls": 0,
            "small_unload_calls": 0,
            "small_load_calls": 0,
        }
        self.key = key
        self.strata_port = 0
        self.ollama_port = 0
        self._servers: list[_Server] = []

    def start(self):
        srv = _Server(("127.0.0.1", 0), _handler(self.state))
        self.strata_port = srv.server_address[1]
        self._servers.append(srv)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        srv2 = _Server(("127.0.0.1", 0), _handler(self.state))
        self.ollama_port = srv2.server_address[1]
        self._servers.append(srv2)
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        return self

    @property
    def ollama_base(self) -> str:
        return f"http://127.0.0.1:{self.ollama_port}"

    def write_instance(self, directory: Path, name: str = "fake-instance.json") -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        p = directory / name
        p.write_text(
            json.dumps(
                {
                    "host": "127.0.0.1",
                    "port": self.strata_port,
                    "api_key": self.key,
                    "model_name": MODEL,
                }
            ),
            encoding="utf-8",
        )
        return p

    def install_env(self, directory: Path) -> None:
        """让引擎/界面走这套假服务（必须在导入或调用前设置）。"""
        import os

        self.write_instance(directory)
        os.environ["SGB_STRATA_DIR"] = str(directory)
        os.environ["SGB_OLLAMA_BASE"] = self.ollama_base

    def stop(self) -> None:
        for s in self._servers:
            try:
                s.shutdown()
                s.server_close()
            except Exception:
                pass
        self._servers.clear()
