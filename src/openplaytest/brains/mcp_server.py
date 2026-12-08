"""Newline-delimited JSON-RPC transport for the OpenPlaytest MCP tools."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from openplaytest.core.blackbox import DualSideBlackbox
from openplaytest.core.capture import ScreenCapturer
from openplaytest.core.exporter import (
    EXPORT_FORMATS,
    export_run,
    render_agent_brief,
    render_github_issue,
)
from openplaytest.types import DisplayRunner, GameAdapter, InputDriver

_PROTOCOL_VERSION = "2024-11-05"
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
    _tool("dump_ui", "Get the semantic UI tree."),
    _tool("invoke_action", "Invoke a semantic game action.", _ACTION_SCHEMA, "action"),
    _tool("click", "Click absolute screen coordinates.", _CLICK_SCHEMA, "x", "y"),
    _tool("capture", "Capture the current game frame."),
    _tool("drain_findings", "Poll logs and return the current findings."),
    _tool("restart_client", "Restart the game client and reconnect the adapter."),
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
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}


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

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(req, dict):
            return _error(None, -32600, "Invalid Request")
        request_id = req.get("id")
        method = req.get("method")
        if req.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return _error(request_id, -32600, "Invalid Request")
        if request_id is not None and type(request_id) not in (str, int, float):
            return _error(None, -32600, "Invalid Request")
        if "id" not in req:
            return None

        params = req.get("params", {})
        if not isinstance(params, dict):
            return _error(request_id, -32602, "Invalid params")
        if method == "initialize":
            result = {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "openplaytest", "version": "1.0.0"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": _TOOLS}
        elif method == "tools/call":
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
            elements = [element.to_dict() for element in self.adapter.dump_ui()]
            return _text_content({"elements": elements})
        if name == "playtest_invoke_action":
            action, params = args.get("action"), args.get("params", {})
            if not isinstance(action, str) or not action or not isinstance(params, dict):
                raise ValueError("Expected an action string and optional params object")
            response = self.adapter.invoke_action(action, params)
            result = _text_content(response)
            if response.get("ok") is False:
                result["isError"] = True
            return result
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
            if response.get("ok") is not False:
                response = {**response, "ok": self.adapter.connect()}
            result = _text_content(response)
            if response.get("ok") is False:
                result["isError"] = True
            return result
        raise ValueError(f"Unknown tool {name!r}")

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
                request = json.loads(line)
            except ValueError:
                response = _error(None, -32700, "Parse error")
            else:
                response = self.handle_request(request)
            if response is not None:
                sink.write(json.dumps(response, ensure_ascii=True) + "\n")
                sink.flush()
