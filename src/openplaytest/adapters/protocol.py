"""Loopback transport for openplaytest-rpc/1.1."""

from __future__ import annotations

import hmac
import json
import os
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import Any
from uuid import uuid4

from openplaytest.types import AdapterLevel, GameStateSnapshot, LogEvent, UIElement

PROTOCOL_VERSION = "1.1"
DEFAULT_CAPABILITIES: tuple[str, ...] = (
    "get_state",
    "dump_ui",
    "invoke_action",
    "drain_errors",
    "get_frame_stats",
    "reload_or_relogin",
    "shutdown",
)

_MAX_LINE = 4 * 1024 * 1024


def _encode(message: dict[str, Any]) -> bytes:
    return json.dumps(message, default=_serialize, allow_nan=False).encode("utf-8") + b"\n"


def _serialize(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"Unsupported RPC value: {type(value).__name__}")


class L2AdapterClient:
    level = AdapterLevel.L2

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 19731,
        token: str = "",
        timeout_sec: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.timeout_sec = timeout_sec
        self.protocol_version: str = "1.0"
        self.server_capabilities: tuple[str, ...] = ()
        self.server_info: dict[str, Any] = {}
        self.capabilities_negotiated: bool = False

    def _request(
        self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None
    ) -> Any:
        request_id = uuid4().hex
        request = {
            "id": request_id,
            "token": self.token,
            "method": method,
            "params": {} if params is None else params,
        }
        timeout = self.timeout_sec if timeout is None else timeout
        deadline = time.monotonic() + timeout
        with socket.create_connection((self.host, self.port), timeout=timeout) as conn:
            conn.settimeout(max(0.001, deadline - time.monotonic()))
            conn.sendall(_encode(request))
            conn.settimeout(max(0.001, deadline - time.monotonic()))
            with conn.makefile("rb") as stream:
                line = stream.readline(_MAX_LINE + 1)
        if len(line) > _MAX_LINE or not line.endswith(b"\n"):
            raise RuntimeError("Incomplete or oversized adapter reply")
        reply = json.loads(line)
        if not isinstance(reply, dict) or reply.get("id") != request_id:
            raise RuntimeError("Adapter reply ID does not match request")
        if reply.get("ok") is not True:
            raise RuntimeError(f"Adapter {method}: {reply.get('error')}")
        return reply.get("result")

    def ping(self, timeout: float | None = None) -> dict[str, Any]:
        reply = self._request("ping", timeout=timeout)
        if not isinstance(reply, dict):
            raise RuntimeError("Expected an adapter ping result object")
        self.server_info = reply
        self.protocol_version = str(reply.get("protocol_version") or "1.0")
        capabilities = reply.get("capabilities")
        if isinstance(capabilities, list) and all(isinstance(c, str) for c in capabilities):
            self.server_capabilities = tuple(capabilities)
            self.capabilities_negotiated = True
        else:
            if "capabilities" not in reply:
                self.protocol_version = "1.0"
            self.server_capabilities = DEFAULT_CAPABILITIES
            self.capabilities_negotiated = False
        return reply

    def connect(self, timeout_sec: float = 15.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout_sec)
        while True:
            remaining = max(0.001, deadline - time.monotonic())
            try:
                reply = self.ping(timeout=min(self.timeout_sec, remaining))
            except OSError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                time.sleep(min(0.1, remaining))
            except (RuntimeError, ValueError):
                return False
            else:
                return reply.get("pong") is True

    def supports(self, capability: str) -> bool:
        if not self.capabilities_negotiated and not self.server_capabilities:
            return capability in DEFAULT_CAPABILITIES
        return capability in self.server_capabilities

    def get_state(self) -> GameStateSnapshot:
        state = self._request("get_state")
        position = state.get("position")
        return GameStateSnapshot(
            ts=float(state.get("ts", time.time())),
            scene=state.get("scene", ""),
            position=None if position is None else (position[0], position[1], position[2]),
            fps=state.get("fps"),
            memory_mb=state.get("memory_mb"),
            active_panels=state.get("active_panels", []),
            ui_tree=[UIElement.from_dict(node) for node in state.get("ui_tree", [])],
            extra=state.get("extra", {}),
        )

    def dump_ui(self, max_depth: int = 6) -> list[UIElement]:
        result = self._request("dump_ui", {"max_depth": max_depth})
        return [UIElement.from_dict(node) for node in result["elements"]]

    def invoke_action(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("invoke_action", {**(params or {}), "action": action})

    def drain_errors(self) -> list[LogEvent]:
        result = self._request("drain_errors")
        return [LogEvent(**event) for event in result["errors"]]

    def get_frame_stats(self) -> dict[str, Any]:
        return self._request("get_frame_stats")

    def capture_frame(self, *, max_width: int = 960, fmt: str = "png") -> dict[str, Any] | None:
        if not self.supports("capture_frame"):
            return None
        result = self._request("capture_frame", {"max_width": max_width, "format": fmt})
        if not isinstance(result, dict):
            raise RuntimeError("Expected a capture_frame result object")
        return result

    def set_time_scale(self, scale: float) -> dict[str, Any]:
        if not self.supports("set_time_scale"):
            return {"ok": False, "supported": False}
        return self._request("set_time_scale", {"scale": float(scale)})

    def reload_or_relogin(self) -> dict[str, Any]:
        return self._request("reload_or_relogin")

    def shutdown(self) -> None:
        self._request("shutdown")

    def close(self) -> None:
        """Requests own their connections."""


class _RPCHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(10.0)
        while not self.server.stopping.is_set():
            try:
                line = self.rfile.readline(_MAX_LINE + 1)
                if not line or len(line) > _MAX_LINE or not line.endswith(b"\n"):
                    return
                response = self.server.dispatch(line)
                try:
                    encoded = _encode(response)
                except (TypeError, ValueError):
                    encoded = _encode(self.server.reply(response["id"], error="Invalid result"))
                if len(encoded) > _MAX_LINE:
                    encoded = _encode(self.server.reply(response["id"], error="Result too large"))
                self.wfile.write(encoded)
            except OSError:
                return


class _ThreadedRPCServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        token: str,
        handlers: dict[str, Callable],
        capabilities: list[str] | tuple[str, ...] | None = None,
        engine: str = "python",
        *,
        require_token: bool,
    ) -> None:
        self.token = token.encode("utf-8")
        self.require_token = require_token
        self.handlers = handlers
        self.capabilities = (
            list(capabilities)
            if capabilities is not None
            else sorted(handlers) or list(DEFAULT_CAPABILITIES)
        )
        for optional in ("capture_frame", "set_time_scale"):
            if optional in handlers and optional not in self.capabilities:
                self.capabilities.append(optional)
        self.engine = engine
        self.stopping = threading.Event()
        self.connections: set[socket.socket] = set()
        self.connections_changed = threading.Condition()
        super().__init__(address, _RPCHandler)

    def process_request(self, request: socket.socket, client_address: tuple[str, int]) -> None:
        with self.connections_changed:
            self.connections.add(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            with self.connections_changed:
                self.connections.discard(request)
                self.connections_changed.notify_all()
            raise

    def shutdown_request(self, request: socket.socket) -> None:
        with self.connections_changed:
            self.connections.discard(request)
            self.connections_changed.notify_all()
        super().shutdown_request(request)

    def close_connections(self) -> None:
        with self.connections_changed:
            connections = list(self.connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RD)
            except OSError:
                pass
        with self.connections_changed:
            self.connections_changed.wait_for(lambda: not self.connections, timeout=1.0)
            connections = list(self.connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()

    @staticmethod
    def reply(request_id: Any, result: Any = None, error: str | None = None) -> dict[str, Any]:
        return {"id": request_id, "ok": error is None, "result": result, "error": error}

    def dispatch(self, line: bytes) -> dict[str, Any]:
        try:
            request = json.loads(line)
        except (ValueError, RecursionError):
            return self.reply(None, error="Invalid JSON request")
        if not isinstance(request, dict):
            return self.reply(None, error="Expected an object")
        request_id = request.get("id")
        if not isinstance(request_id, (str, int)) or isinstance(request_id, bool):
            return self.reply(None, error="Invalid request ID")
        if self.require_token and not self.token:
            return self.reply(request_id, error="Adapter token is required")
        token = request.get("token", "")
        if self.token and (
            not isinstance(token, str)
            or not hmac.compare_digest(self.token, token.encode("utf-8", errors="surrogatepass"))
        ):
            return self.reply(request_id, error="Invalid token")
        method = request.get("method")
        params = request.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            return self.reply(request_id, error="Expected a method and parameter object")
        try:
            if method in self.handlers:
                return self.reply(request_id, self.handlers[method](params))
            if method == "ping":
                ping = {
                    "pong": True,
                    "protocol_version": PROTOCOL_VERSION,
                    "capabilities": list(self.capabilities),
                    "pid": os.getpid(),
                    "engine": self.engine,
                    "ts": time.time(),
                }
                return self.reply(request_id, ping)
        except Exception as exc:
            return self.reply(request_id, error=f"{type(exc).__name__}: {exc}")
        return self.reply(request_id, error=f"Unknown method: {method}")


class L2AdapterServer:
    """Dispatch RPC requests on loopback.

    A configured token is always checked. Pass require_token=True to reject
    requests when no token is configured.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str = "",
        handlers: dict[str, Callable] | None = None,
        capabilities: list[str] | tuple[str, ...] | None = None,
        engine: str = "python",
        *,
        require_token: bool = False,
    ) -> None:
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("The L2 server only binds to IPv4 loopback")
        self._host = "127.0.0.1"
        self._port = port
        self._token = token
        self._require_token = require_token
        self._handlers = dict(handlers or {})
        self._capabilities = None if capabilities is None else tuple(capabilities)
        self._engine = engine
        self._lock = threading.Lock()
        self._server: _ThreadedRPCServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        with self._lock:
            return self._server.server_address[1] if self._server else self._port

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            server = _ThreadedRPCServer(
                (self._host, self._port),
                self._token,
                self._handlers,
                self._capabilities,
                self._engine,
                require_token=self._require_token,
            )
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.1},
                daemon=True,
                name="openplaytest-l2",
            )
            try:
                thread.start()
            except Exception:
                server.server_close()
                raise
            self._server = server
            self._thread = thread

    def stop(self) -> None:
        with self._lock:
            if self._server is None:
                return
            self._server.stopping.set()
            self._server.shutdown()
            self._server.close_connections()
            self._server.server_close()
            if self._thread is not None:
                self._thread.join()
            self._server = None
            self._thread = None
