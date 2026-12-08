"""Inspect live adapter state and expose it through a loopback HTTP server."""

from __future__ import annotations

import json
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from inspect import Parameter, signature
from threading import Lock, Thread
from typing import Any
from urllib.parse import parse_qs, urlsplit

from openplaytest.core.report_assets import load_asset
from openplaytest.types import UIElement


def flatten_ui_elements(elements: list[UIElement]) -> list[tuple[int, UIElement]]:
    """Return nodes in depth-first order, with roots at depth zero."""
    flattened = []
    stack = [(0, element) for element in reversed(elements)]
    while stack:
        depth, element = stack.pop()
        flattened.append((depth, element))
        stack.extend((depth + 1, child) for child in reversed(element.children))
    return flattened


def _filter_tree(
    elements: list[UIElement], keyword: str, role: str, visible_only: bool
) -> tuple[list[UIElement], list[UIElement]]:
    keyword = keyword.casefold()
    role = role.casefold()
    matches = []

    def visit(nodes: list[UIElement]) -> list[UIElement]:
        filtered = []
        for node in nodes:
            matched = (
                (not visible_only or node.visible)
                and (not role or role == node.role.casefold())
                and (
                    not keyword
                    or any(keyword in value.casefold() for value in (
                        node.id, node.name, node.text, node.role
                    ))
                )
            )
            if matched:
                matches.append(node)
            children = visit(node.children)
            if matched or children:
                filtered.append(replace(node, children=children, meta=dict(node.meta)))
        return filtered

    return visit(elements), matches


def filter_ui_elements(
    elements: list[UIElement], keyword: str = "", *, role: str = "", visible_only: bool = False
) -> list[UIElement]:
    """Clone matching nodes and the ancestors needed to retain their paths."""
    return _filter_tree(elements, keyword, role, visible_only)[0]


def suggest_locators(element: UIElement) -> dict[str, str]:
    """Return script steps for the first available ID, name, or text."""
    target = element.id or element.name or element.text
    if not target:
        return {}
    quoted = json.dumps(target, ensure_ascii=False).replace("\x7f", r"\u007f")
    return {
        op: f'[[brain.script_steps]]\nop = "{op}"\ntarget = {quoted}{suffix}'
        for op, suffix in (
            ("click_element", ""),
            ("wait_for_element", "\ntimeout_sec = 5.0"),
            ("assert_element_visible", ""),
        )
    }


def format_ui_tree(
    elements: list[UIElement], *, color: bool = False, show_bounds: bool = True
) -> str:
    """Render the tree as text for a terminal."""
    lines = []

    def visit(nodes: list[UIElement], prefix: str) -> None:
        for index, node in enumerate(nodes):
            last = index == len(nodes) - 1
            branch = "└── " if last else "├── "
            # Quote text and escape control characters even in adapter-provided labels.
            label = f"[{json.dumps(node.role, ensure_ascii=False)[1:-1]}]"
            parts = [f"\033[36m{label}\033[0m" if color else label]
            if node.id or node.name:
                parts.append(json.dumps(node.id or node.name, ensure_ascii=False)[1:-1])
            if node.text:
                parts.append(json.dumps(node.text, ensure_ascii=False))
            if show_bounds and node.bounds is not None:
                parts.append(f"({','.join(map(str, node.bounds))})")
            if not node.visible:
                parts.append("hidden")
            if not node.enabled:
                parts.append("disabled")
            lines.append(prefix + branch + " ".join(parts))
            visit(node.children, prefix + ("    " if last else "│   "))

    visit(elements, "")
    return "\n".join(lines)


def _dump_ui(adapter: Any, max_depth: int) -> list[UIElement]:
    dump = adapter.dump_ui
    try:
        params = signature(dump).parameters
    except (TypeError, ValueError):
        return dump()
    depth = params.get("max_depth")
    if depth is not None and depth.kind == Parameter.POSITIONAL_ONLY:
        return dump(max_depth)
    if (depth is not None and depth.kind != Parameter.VAR_POSITIONAL) or any(
        param.kind == Parameter.VAR_KEYWORD for param in params.values()
    ):
        return dump(max_depth=max_depth)
    return dump()


def _protocol_metadata(adapter: Any) -> dict[str, Any]:
    return {
        "protocol_version": getattr(adapter, "protocol_version", "1.0"),
        "capabilities": list(getattr(adapter, "server_capabilities", ())),
    }


def inspect_snapshot(
    adapter: Any,
    *,
    filter_keyword: str = "",
    role: str = "",
    visible_only: bool = False,
    max_depth: int = 6,
    invoke_action: str | None = None,
    invoke_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture state and UI, optionally refreshing after an adapter action."""
    state = adapter.get_state()
    elements = _dump_ui(adapter, max_depth)
    invoke_result = None
    if invoke_action is not None:
        invoke_result = adapter.invoke_action(invoke_action, invoke_params or {})
        state = adapter.get_state()
        elements = _dump_ui(adapter, max_depth)

    filtered, matches = _filter_tree(elements, filter_keyword, role, visible_only)
    locators = {}
    for element in matches:
        key = element.id or element.name or element.text
        if key:
            locators.setdefault(key, suggest_locators(element))
    return {
        "state": state.to_dict(),
        "elements": [element.to_dict() for element in elements],
        "filtered_elements": [element.to_dict() for element in filtered],
        "total_elements": len(flatten_ui_elements(elements)),
        "matched_elements": len(matches),
        "locators": locators,
        "invoke_result": invoke_result,
        **_protocol_metadata(adapter),
    }


class _RequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send(self, status: HTTPStatus, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

    def _allowed(self) -> bool:
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update(("127.0.0.1", "localhost"))
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host in hosts and (origin is None or origin == f"http://{host}"):
            return True
        self._json({"ok": False, "error": "Expected a local request"}, HTTPStatus.FORBIDDEN)
        return False

    def do_GET(self) -> None:
        if not self._allowed():
            return
        url = urlsplit(self.path)
        if url.path == "/":
            try:
                html = load_asset("inspector_web.html")
            except FileNotFoundError:
                html = "<!doctype html><title>OpenPlaytest Inspector</title><h1>UI Inspector</h1>"
            self._send(HTTPStatus.OK, "text/html; charset=utf-8", html.encode("utf-8"))
            return

        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        adapter = self.server.adapter
        try:
            with self.server.adapter_lock:
                payload, status = self._get_api(url.path, query, adapter)
        except Exception as exc:
            payload, status = {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR
        self._json(payload, status)

    @staticmethod
    def _get_api(
        path: str, query: dict[str, str], adapter: Any
    ) -> tuple[dict[str, Any], HTTPStatus]:
        if path == "/api/state":
            return {
                "ok": True,
                "state": adapter.get_state().to_dict(),
                **_protocol_metadata(adapter),
            }, HTTPStatus.OK
        if path == "/api/ui":
            elements = adapter.dump_ui()
            filtered, matches = _filter_tree(
                elements,
                query.get("filter", ""),
                query.get("role", ""),
                query.get("visible_only", "").casefold() in {"1", "true", "yes", "on"},
            )
            return {
                "ok": True,
                "elements": [element.to_dict() for element in filtered],
                "total": len(flatten_ui_elements(elements)),
                "matched": len(matches),
            }, HTTPStatus.OK
        if path == "/api/locators":
            target = query.get("target", "").casefold()
            if target:
                nodes = flatten_ui_elements(adapter.dump_ui())
                for field in ("id", "name", "text"):
                    for _, element in nodes:
                        if getattr(element, field).casefold() == target:
                            return {
                                "ok": True,
                                "element": element.to_dict(),
                                "snippets": suggest_locators(element),
                            }, HTTPStatus.OK
            return {"ok": False, "error": "UI element not found"}, HTTPStatus.NOT_FOUND
        return {"ok": False, "error": "Endpoint not found"}, HTTPStatus.NOT_FOUND

    def do_POST(self) -> None:
        if not self._allowed():
            return
        if urlsplit(self.path).path != "/api/invoke":
            self._json({"ok": False, "error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 * 1024:
                raise ValueError("Expected a JSON body of up to 1 MiB")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            action = body.get("action")
            params = body.get("params", {})
            if action is None and body.get("op") == "click":
                target_id = body.get("target_id")
                if not isinstance(target_id, str) or not target_id.strip():
                    raise ValueError("Expected a nonempty target_id")
                action, params = "click", {"target_id": target_id}
            if not isinstance(action, str) or not action.strip() or not isinstance(params, dict):
                raise ValueError("Expected a nonempty action and a params object")
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        adapter = self.server.adapter
        try:
            with self.server.adapter_lock:
                result = adapter.invoke_action(action, params)
                payload = {
                    "ok": result.get("ok", True),
                    "result": result,
                    "state": adapter.get_state().to_dict(),
                    "elements": [element.to_dict() for element in adapter.dump_ui()],
                }
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._json(payload)


class _HTTPServer(ThreadingHTTPServer):
    def __init__(self, port: int, adapter: Any) -> None:
        self.adapter = adapter
        self.adapter_lock = Lock()
        super().__init__(("127.0.0.1", port), _RequestHandler)


class InspectorWebServer:
    """Run the inspector on IPv4 loopback, in the background or foreground."""

    def __init__(self, adapter: Any, host: str = "127.0.0.1", port: int = 0) -> None:
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("The inspector server only binds to IPv4 loopback")
        self._adapter = adapter
        self._port = port
        self._server: _HTTPServer | None = None
        self._thread: Thread | None = None
        self._lock = Lock()

    @property
    def port(self) -> int:
        with self._lock:
            return self._server.server_address[1] if self._server else self._port

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            server = _HTTPServer(self._port, self._adapter)
            thread = Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.1},
                name="openplaytest-inspector",
                daemon=True,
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
            self._server.shutdown()
            self._server.server_close()
            if self._thread is not None:
                self._thread.join()
            self._server = None
            self._thread = None

    def serve_forever(self) -> None:
        with self._lock:
            if self._server is not None:
                raise RuntimeError("The inspector server is already running")
            server = _HTTPServer(self._port, self._adapter)
            self._server = server
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass
        finally:
            with self._lock:
                if self._server is server:
                    server.server_close()
                    self._server = None

    def __enter__(self) -> InspectorWebServer:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()
