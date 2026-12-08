"""Newline-delimited JSON-RPC transport for the OpenPlaytest MCP tools."""

from __future__ import annotations

import base64
import json
import math
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, TextIO

import openplaytest
from openplaytest.core.blackbox import DualSideBlackbox
from openplaytest.core.capture import ScreenCapturer
from openplaytest.core.exporter import (
    EXPORT_FORMATS,
    export_run,
    render_agent_brief,
    render_github_issue,
)
from openplaytest.types import DisplayRunner, GameAdapter, InputDriver

_PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2024-11-05")
_PROTOCOL_VERSION_META = "io.modelcontextprotocol/protocolVersion"
_SELECTOR_FIELDS = ("id", "name", "text", "role")
_ACTION_SCHEMA = {"action": {"type": "string"}, "params": {"type": "object"}}
_CLICK_SCHEMA = {
    "x": {"type": "integer"},
    "y": {"type": "integer"},
    "button": {"type": "string", "default": "left"},
}


def _tool(
    name: str, description: str, properties: dict[str, Any] | None = None, *required: str
) -> dict[str, Any]:
    return {
        "name": f"playtest_{name}",
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": list(required),
        },
    }


_TOOLS = [
    _tool("get_state", "Get the current game state."),
    _tool(
        "dump_ui",
        "Get semantic UI elements with optional filters. "
        "Counts reflect matches before and after the limit.",
        {
            "filter": {"type": "string"},
            "role": {"type": "string"},
            "max_depth": {"type": "integer", "minimum": 0, "default": 6},
            "limit": {"type": "integer", "minimum": 0, "default": 100},
            "visible_only": {"type": "boolean", "default": False},
        },
    ),
    _tool("invoke_action", "Invoke a semantic game action.", _ACTION_SCHEMA, "action"),
    _tool("click", "Click absolute screen coordinates.", _CLICK_SCHEMA, "x", "y"),
    _tool("capture", "Capture the current game frame."),
    _tool("drain_findings", "Poll logs and return the current findings."),
    _tool("restart_client", "Restart the game client and reconnect the adapter."),
    _tool(
        "click_element",
        "Find and click a visible UI element by id, name, or text.",
        {
            "target": {"type": "string"},
            "role": {"type": "string"},
            "timeout_sec": {"type": "number", "default": 3.0},
        },
        "target",
    ),
    _tool(
        "wait_for",
        "Wait until all supplied scene, visible element, and panel conditions match.",
        {
            "scene": {"type": "string"},
            "element": {"type": "string"},
            "panel": {"type": "string"},
            "timeout_sec": {"type": "number", "default": 5.0},
            "poll_interval_sec": {"type": "number", "exclusiveMinimum": 0, "default": 0.2},
        },
    ),
    _tool(
        "move_keys",
        "Hold movement keys together, or tap them when seconds is zero.",
        {
            "keys": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "seconds": {"type": "number"},
        },
        "keys",
        "seconds",
    ),
    _tool(
        "export_agent_brief",
        "Export a structured Coding-Agent bug-fix brief from a completed patrol run "
        "directory or live findings.",
        {
            "run_dir": {
                "type": "string",
                "description": (
                    "Optional path to a patrol run directory or patrol_result.json. "
                    "If omitted, exports live blackbox findings."
                ),
            },
            "finding": {
                "type": "string",
                "description": "Optional finding fingerprint to filter.",
            },
            "format": {"type": "string", "enum": list(EXPORT_FORMATS), "default": "agent-brief"},
        },
    ),
]
_TOOL_NAMES = {tool["name"] for tool in _TOOLS}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _text_content(value: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}]}


def _tool_response(response: dict[str, Any]) -> dict[str, Any]:
    result = _text_content(response)
    if response.get("ok") is False:
        result["isError"] = True
    return result


def _string_arg(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if key in args and not isinstance(value, str):
        raise ValueError(f"Expected {key} to be a string")
    return value


def _number_arg(args: dict[str, Any], key: str, default: float | None = None) -> float:
    value = args.get(key, default)
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"Expected {key} to be a finite number")
    return float(value)


def _ui_elements(
    elements: Iterable[Any], depth: int = 0, visible: bool = True
) -> Iterator[tuple[dict[str, Any], int, bool]]:
    for element in elements:
        data = element if isinstance(element, dict) else element.to_dict()
        children = data.get("children", ())
        element_depth = data.get("depth", depth)
        element_visible = visible and bool(data.get("visible", data.get("is_visible", True)))
        fields = {key: value for key, value in data.items() if key != "children"}
        yield fields, element_depth, element_visible
        if children:
            yield from _ui_elements(children, depth + 1, element_visible)


def _find_element(
    elements: Iterable[tuple[dict[str, Any], int, bool]],
    target: str,
    role: str | None = None,
) -> dict[str, Any] | None:
    target = target.casefold()
    partial = None
    for element, _, visible in elements:
        if not visible or (role is not None and element.get("role") != role):
            continue
        labels = [str(element.get(field) or "").casefold() for field in _SELECTOR_FIELDS[:3]]
        if target in labels:
            return element
        if partial is None and any(target in label for label in labels):
            partial = element
    return partial


def _poll(check: Callable[[], Any], timeout: float, interval: float) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        match = check()
        if match:
            return match
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(interval, remaining))


class PlaytestMCPServer:
    def __init__(
        self,
        adapter: GameAdapter,
        blackbox: DualSideBlackbox | None = None,
        input_driver: InputDriver | None = None,
        capturer: ScreenCapturer | None = None,
        runner: DisplayRunner | None = None,
    ) -> None:
        self.adapter = adapter
        self.blackbox = blackbox
        self.input_driver = input_driver
        self.capturer = capturer
        self.runner = runner
        self._initialized = False
        self._initialize_received = False
        self._protocol_version: str | None = None

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(req, dict):
            return _error(None, -32600, "Invalid Request")
        request_id = req.get("id")
        method = req.get("method")
        if req.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return _error(request_id, -32600, "Invalid Request")
        if request_id is not None and (type(request_id) not in (str, int, float) or (isinstance(request_id, float) and not math.isfinite(request_id))):
            return _error(None, -32600, "Invalid Request")
        if "id" not in req:
            if method == "notifications/initialized":
                self._initialized = self._initialize_received
            return None

        params = req.get("params", {})
        if not isinstance(params, dict):
            return _error(request_id, -32602, "Invalid params")
        for container in (req, params):
            if "_meta" in container:
                meta = container["_meta"]
                if not isinstance(meta, dict):
                    return _error(request_id, -32602, "_meta must be an object")
                if _PROTOCOL_VERSION_META in meta and not isinstance(meta[_PROTOCOL_VERSION_META], str):
                    return _error(request_id, -32602, "protocolVersion must be a string")
        server_info = {"name": "openplaytest", "version": openplaytest.__version__}
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in _PROTOCOL_VERSIONS else _PROTOCOL_VERSIONS[0]
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": server_info,
            }
            self._protocol_version = version
            self._initialize_received = True
        elif method == "notifications/initialized":
            self._initialized = self._initialize_received
            return None
        elif method == "server/discover":
            result = {
                "protocolVersions": list(_PROTOCOL_VERSIONS),
                "capabilities": {"tools": {"listChanged": False}},
                "instructions": (
                    "Use playtest_get_state and playtest_dump_ui to inspect the game. "
                    "Use semantic tools to interact and playtest_drain_findings to inspect errors."
                ),
                "ttlMs": 300000,
                "cacheScope": "client",
                "_meta": {"serverInfo": server_info},
            }
        elif method == "ping":
            result = {}
        elif method in ("tools/list", "tools/call"):
            # The params metadata takes precedence over the top-level fallback.
            for metadata in (params.get("_meta"), req.get("_meta")):
                if isinstance(metadata, dict) and _PROTOCOL_VERSION_META in metadata:
                    if metadata[_PROTOCOL_VERSION_META] not in _PROTOCOL_VERSIONS:
                        return _error(request_id, -32602, "Unsupported protocol version")
                    self._protocol_version = metadata[_PROTOCOL_VERSION_META]
                    break
            if method == "tools/list":
                result = {"tools": _TOOLS}
            else:
                name, arguments = params.get("name"), params.get("arguments", {})
                if not isinstance(name, str) or name not in _TOOL_NAMES:
                    return _error(request_id, -32602, "Unknown tool")
                if not isinstance(arguments, dict):
                    return _error(request_id, -32602, "Invalid tool arguments")
                try:
                    result = self._call_tool(name, arguments)
                except Exception as exc:
                    result = _text_content({"error": str(exc) or type(exc).__name__})
                    result["isError"] = True
        else:
            return _error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "playtest_get_state":
            return _text_content(self.adapter.get_state().to_dict())
        if name == "playtest_dump_ui":
            return _text_content(self._dump_ui(args))
        if name == "playtest_click_element":
            return _tool_response(self._click_element(args))
        if name == "playtest_wait_for":
            return _tool_response(self._wait_for(args))
        if name == "playtest_move_keys":
            return _text_content(self._move_keys(args))
        if name == "playtest_invoke_action":
            action, params = args.get("action"), args.get("params", {})
            if not isinstance(action, str) or not action or not isinstance(params, dict):
                raise ValueError("Expected an action string and optional params object")
            response = self.adapter.invoke_action(action, params)
            return _tool_response(response)
        if name == "playtest_click":
            if self.input_driver is None:
                raise RuntimeError("Input driver is unavailable")
            x, y, button = args.get("x"), args.get("y"), args.get("button", "left")
            if type(x) is not int or type(y) is not int or not isinstance(button, str):
                raise ValueError("Expected integer x and y coordinates and an optional button")
            self.input_driver.click(x, y, button)
            return _text_content({"ok": True})
        if name == "playtest_capture":
            return self._capture()
        if name == "playtest_drain_findings":
            return _text_content({"findings": self._drain_findings()})
        if name == "playtest_export_agent_brief":
            fmt = args.get("format", "agent-brief")
            run_dir = args.get("run_dir", "")
            fingerprint = args.get("finding", "")
            if fmt not in EXPORT_FORMATS:
                raise ValueError(f"Unsupported export format: {fmt!r}")
            if not isinstance(run_dir, str) or not isinstance(fingerprint, str):
                raise ValueError("Expected run_dir and finding to be strings")
            if run_dir:
                markdown, _ = export_run(run_dir, fmt=fmt, finding_fingerprint=fingerprint or None)
            else:
                data = {
                    "run_id": "live",
                    "adapter_level": self.adapter.level.value,
                    "brain_name": "mcp",
                    "findings": self._drain_findings(),
                    "live": True,
                }
                render = render_agent_brief if fmt == "agent-brief" else render_github_issue
                markdown = render(data, Path("."), finding_fingerprint=fingerprint or None)
            return _text_content({"format": fmt, "markdown": markdown})
        if name == "playtest_restart_client":
            if self.runner is None:
                raise RuntimeError("Display runner is unavailable")
            response = self.runner.restart_client()
            client_pid = response.get("client_pid")
            if (
                client_pid is not None
                and self.capturer is not None
                and hasattr(self.capturer, "rebind_target")
            ):
                self.capturer.rebind_target(target_pid=client_pid)
            if response.get("ok") is not False:
                response = {**response, "ok": self.adapter.connect()}
            return _tool_response(response)
        raise ValueError(f"Unknown tool {name!r}")

    def _dump_ui(self, args: dict[str, Any]) -> dict[str, Any]:
        query = (_string_arg(args, "filter") or "").casefold()
        role = _string_arg(args, "role")
        max_depth, limit = args.get("max_depth", 6), args.get("limit", 100)
        visible_only = args.get("visible_only", False)
        if any(type(value) is not int or value < 0 for value in (max_depth, limit)):
            raise ValueError("Expected non-negative integer max_depth and limit")
        if not isinstance(visible_only, bool):
            raise ValueError("Expected visible_only to be a boolean")
        matching = []
        total = 0
        for element, depth, visible in _ui_elements(self.adapter.dump_ui()):
            if depth > max_depth or (visible_only and not visible):
                continue
            if role is not None and element.get("role") != role:
                continue
            if query and not any(
                query in str(element.get(field) or "").casefold() for field in _SELECTOR_FIELDS
            ):
                continue
            total += 1
            if len(matching) < limit:
                matching.append(element)
        returned = matching
        return {
            "elements": returned,
            "total_elements": total,
            "returned_elements": len(returned),
            "truncated": total > len(returned),
        }

    def _click_element(self, args: dict[str, Any]) -> dict[str, Any]:
        target, role = _string_arg(args, "target"), _string_arg(args, "role")
        if not target:
            raise ValueError("Expected a non-empty target string")
        timeout = min(60.0, max(0.0, _number_arg(args, "timeout_sec", 3.0)))
        element = _poll(
            lambda: _find_element(_ui_elements(self.adapter.dump_ui()), target, role), timeout, 0.2
        )
        if element is None or element.get("enabled", True) is False:
            return {"ok": False, "error": f"UI element {target!r} was not found"}
        element_id = element.get("id") or target
        click = getattr(self.adapter, "click_element", None)
        semantic_failed = False
        if callable(click):
            response = click(element_id)
            if isinstance(response, dict):
                if response.get("ok") is not False:
                    return {**response, "element": response.get("element", element_id)}
                semantic_failed = True
            elif response is not False:
                return {"ok": True, "element": element_id}
            else:
                semantic_failed = True
        if self.input_driver is None:
            raise RuntimeError("Input driver is unavailable")
        element = _find_element(_ui_elements(self.adapter.dump_ui()), target, role)
        if (
            element is None
            or element.get("visible", element.get("is_visible", True)) is False
            or element.get("enabled", True) is False
        ):
            return {"ok": False, "error": f"UI element {target!r} is no longer clickable"}
        if semantic_failed and (element.get("id") or target) != element_id:
            return {"ok": False, "error": f"UI element {target!r} changed during semantic click"}
        bounds = element.get("bounds")
        if isinstance(bounds, dict):
            bounds = (bounds.get("x"), bounds.get("y"), bounds.get("width"), bounds.get("height"))
        if (
            not isinstance(bounds, (list, tuple))
            or len(bounds) != 4
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds)
        ):
            raise ValueError(f"UI element {element_id!r} has no usable bounds")
        x, y, width, height = bounds
        self.input_driver.click(int(x + width / 2), int(y + height / 2), "left")
        return {"ok": True, "element": element_id}

    def _wait_for(self, args: dict[str, Any]) -> dict[str, Any]:
        scene = _string_arg(args, "scene")
        target = _string_arg(args, "element")
        panel = _string_arg(args, "panel")
        if not (scene or target or panel):
            raise ValueError("Expected a scene, element, or panel to wait for")
        timeout = min(30.0, max(0.0, _number_arg(args, "timeout_sec", 5.0)))
        interval = _number_arg(args, "poll_interval_sec", 0.2)
        interval = max(0.05, interval)

        def matches() -> bool:
            panel_matched = not panel
            if scene or panel:
                state = self.adapter.get_state().to_dict()
                if scene and state.get("scene") != scene:
                    return False
                if panel:
                    extra = state.get("extra") or {}
                    for data in (state, extra):
                        panels = data.get("active_panels") or data.get("open_panels") or data.get("panels") or ()
                        if isinstance(panels, str):
                            panels = (panels,)
                        if panel == data.get("panel") or panel in panels:
                            panel_matched = True
                            break
            if not target and panel_matched:
                return True
            elements = list(_ui_elements(self.adapter.dump_ui()))
            if panel and not panel_matched and _find_element(elements, panel, "panel") is None:
                return False
            return not target or _find_element(elements, target) is not None

        if _poll(matches, timeout, interval):
            return {"ok": True}
        return {"ok": False, "error": "Timed out waiting for the requested conditions"}

    def _move_keys(self, args: dict[str, Any]) -> dict[str, Any]:
        keys = args.get("keys")
        if not isinstance(keys, list) or not keys or any(not isinstance(key, str) or not key for key in keys):
            raise ValueError("Expected keys to be a non-empty list of key names")
        seconds = min(10.0, max(0.0, _number_arg(args, "seconds")))
        if self.input_driver is None:
            raise RuntimeError("Input driver is unavailable")
        hold_keys = getattr(self.input_driver, "hold_keys", None)
        press_keys = getattr(self.input_driver, "press_keys", None)
        if callable(hold_keys) and (seconds > 0 or not callable(press_keys)):
            hold_keys(keys, seconds)
        elif callable(press_keys):
            press_keys(keys)
        else:
            raise RuntimeError("Input driver does not support key presses")
        return {"ok": True}

    def _drain_findings(self) -> list[dict[str, Any]]:
        if self.blackbox is None:
            return []
        self.blackbox.poll_logs()
        for event in self.adapter.drain_errors():
            self.blackbox.ingest_event(event)
        return [finding.to_dict() for finding in self.blackbox.findings()]

    def _capture(self) -> dict[str, Any]:
        if self.capturer is None:
            raise RuntimeError("Screen capturer is unavailable")
        state = self.adapter.get_state()
        frame = self.capturer.capture(synthetic_rgb=state.extra.get("synthetic_rgb"))
        if frame is None or not frame.image_bytes:
            raise RuntimeError("No frame captured")
        image_format = "jpeg" if frame.image_format == "jpg" else frame.image_format
        return {
            "content": [
                {
                    "type": "image",
                    "data": base64.b64encode(frame.image_bytes).decode("ascii"),
                    "mimeType": f"image/{image_format}",
                }
            ]
        }

    def serve_stdio(
        self, in_stream: TextIO | None = None, out_stream: TextIO | None = None
    ) -> None:
        source = sys.stdin if in_stream is None else in_stream
        sink = sys.stdout if out_stream is None else out_stream
        for line in source:
            if not line.strip():
                continue
            try:
                request = json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Invalid JSON number {value}")))
            except ValueError:
                response = _error(None, -32700, "Parse error")
            else:
                response = self.handle_request(request)
            if response is not None:
                sink.write(json.dumps(response, ensure_ascii=True, allow_nan=False) + "\n")
                sink.flush()
