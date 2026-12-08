"""Convert reproduction traces or live L2 actions into scripted playtests."""

from __future__ import annotations

import json
import os
import re
import threading
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from openplaytest.brains.scripted import _find_element
from openplaytest.core.local_http import is_allowed_local_request, read_json_body
from openplaytest.core.replay import load_repro_actions
from openplaytest.core.report_assets import load_asset

_PRESERVED_OPS = {
    "wait_for_scene",
    "wait_for_element",
    "wait_for_panel",
    "wait_for_state",
    "assert_scene",
    "assert_element_visible",
    "assert_no_errors",
    "assert_no_p0",
    "restart_client_and_verify",
}


def _invoke_step(action: str, params: dict[str, Any]) -> dict[str, Any]:
    step: dict[str, Any] = {"op": "invoke", "action": action}
    if params:
        step["params"] = params
    return step


def _sorted_keys(keys: str | list[str]) -> list[str]:
    return [keys] if isinstance(keys, str) else sorted(set(keys))


def _trace_steps(op: str | None, payload: dict[str, Any]) -> list[dict[str, Any]]:
    if op in {"invoke", "invoke_action"}:
        return [_invoke_step(payload["action"], payload.get("params") or {})]
    if op == "click_element":
        for key in ("target", "target_id", "id", "name", "text"):
            if target := payload.get(key):
                step: dict[str, Any] = {"op": op, "target": target}
                if payload.get("timeout_sec") is not None:
                    step["timeout_sec"] = payload["timeout_sec"]
                return [step]
    if op == "click":
        if target := payload.get("target_id"):
            return [{"op": "click_element", "target": target}]
        params = {key: payload[key] for key in ("x", "y", "button") if key in payload}
        return [_invoke_step("click", params)]
    if op in {"move_keys", "move_keys_tick"}:
        duration = payload.get("duration_sec", payload.get("seconds", payload.get("duration")))
        seconds = (
            float(duration) if duration is not None else float(payload.get("step_ms", 200)) / 1000
        )
        if "keys" in payload:
            return [{"op": "move_keys", "keys": _sorted_keys(payload["keys"]), "seconds": seconds}]
        chunks = payload.get("key_chunks") or []
        if chunks:
            key_sets = [_sorted_keys(keys) for keys in chunks]
            if all(keys == key_sets[0] for keys in key_sets):
                return [{"op": "move_keys", "keys": key_sets[0], "seconds": seconds}]
            return [
                {"op": "move_keys", "keys": keys, "seconds": seconds / len(chunks)}
                for keys in key_sets
            ]
        return [{"op": "move_keys", "keys": [], "seconds": seconds}]
    if op == "wait":
        return [{"op": op, "seconds": float(payload.get("seconds", 0.0))}]
    if op == "snapshot":
        label = payload.get("label")
        return [{"op": op, "label": label}] if label is not None else [{"op": op}]
    if op == "scene_change" and (scene := payload.get("scene")):
        return [{"op": "wait_for_scene", "scene": scene, "timeout_sec": 5.0}]
    if op in _PRESERVED_OPS:
        return [{"op": op, **{key: value for key, value in payload.items() if key != "op"}}]
    return []


def extract_steps_from_repro(
    target: str | Path, *, merge_moves: bool = True, min_wait_sec: float = 0.05
) -> tuple[list[dict[str, Any]], Path]:
    """Extract script steps in trace order and coalesce adjacent timed actions."""
    actions, source = load_repro_actions(target)
    steps: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None
    previous_click_target = None
    scripted_move_keys = None

    def flush() -> None:
        nonlocal pending
        if pending is not None:
            if pending["op"] == "move_keys":
                pending["seconds"] = round(pending["seconds"], 3)
                steps.append(pending)
            elif pending["seconds"] >= min_wait_sec:
                steps.append(pending)
            pending = None

    for event in actions:
        op = event.get("type")
        payload = event.get("payload") or {}
        if op in {"script_step", "step"}:
            op = payload.get("op")
        converted = _trace_steps(op, payload)

        # ScriptedBrain records the complete move followed by its implementation ticks.
        if op == "move_keys_tick" and scripted_move_keys is not None and all(
            step["keys"] == scripted_move_keys for step in converted
        ):
            continue
        scripted_move_keys = (
            converted[0]["keys"] if op == "move_keys" and payload.get("op") == op else None
        )

        duplicate_click = (
            op == "click"
            and previous_click_target is not None
            and payload.get("target_id") == previous_click_target
        )
        previous_click_target = (
            converted[0]["target"] if op == "click_element" and converted else None
        )
        if duplicate_click:
            continue
        if not converted:
            flush()

        for step in converted:
            step_op = step["op"]
            if (
                pending is not None
                and pending["op"] == step_op
                and (step_op == "wait" or (merge_moves and pending["keys"] == step["keys"]))
            ):
                pending["seconds"] += step["seconds"]
                continue
            flush()
            if step_op in {"wait", "move_keys"}:
                pending = step
            else:
                steps.append(step)
    flush()
    return steps, source


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else _toml_string(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if isinstance(value, dict):
        fields = ", ".join(f"{_toml_key(key)} = {_toml_value(item)}" for key, item in value.items())
        return "{ " + fields + " }" if fields else "{}"
    raise ValueError(f"Cannot represent {value!r} in TOML")


def render_recorded_toml(
    steps: list[dict[str, Any]],
    *,
    project_name: str = "Recorded Playtest",
    host: str = "127.0.0.1",
    port: int = 19731,
    adapter_level: str = "L2",
    client_cmd: list[str] | None = None,
) -> str:
    """Render a standalone OpenPlaytest configuration."""
    lines = [
        f"project_name = {_toml_string(project_name)}",
        "",
        "[runner]",
        'backend = "local"',
        f"client_cmd = {_toml_value(client_cmd or [])}",
        "",
        "[adapter]",
        f"level = {_toml_string(adapter_level)}",
        f"host = {_toml_string(host)}",
        f"port = {port}",
        "",
        "[brain]",
        'kind = "scripted"',
    ]
    if not steps:
        lines.append("script_steps = []")
    for step in steps:
        lines.extend(("", "[[brain.script_steps]]"))
        lines.extend(f"{_toml_key(key)} = {_toml_value(value)}" for key, value in step.items())
    lines.extend(("", "[report]", 'output_dir = "runs"', ""))
    return "\n".join(lines)


def record_from_repro(
    target: str | Path,
    out_path: str | Path | None = None,
    *,
    project_name: str = "Recorded Playtest",
    port: int = 19731,
) -> tuple[str, list[dict[str, Any]], Path]:
    """Turn a trace into TOML and optionally write it to disk."""
    steps, source = extract_steps_from_repro(target)
    toml = render_recorded_toml(steps, project_name=project_name, port=port)
    if out_path is not None:
        destination = Path(out_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(toml, encoding="utf-8", newline="\n")
    return toml, steps, source


class LiveRecorderSession:
    """Collect scripted steps while driving a connected L2 adapter."""

    def __init__(
        self,
        adapter: Any,
        project_name: str = "Recorded Playtest",
        host: str = "127.0.0.1",
        port: int = 19731,
        out_path: str | Path = "openplaytest.toml",
        *,
        auto_panel_waits: bool = False,
    ) -> None:
        self.adapter = adapter
        self.project_name = project_name
        self.host = host
        self.port = port
        self.out_path = Path(out_path)
        self.auto_panel_waits = auto_panel_waits
        self.steps: list[dict[str, Any]] = []
        self.last_scene: str | None = None
        self.last_panels: list[str] = []
        self._lock = threading.Lock()

    def _poll_state(self) -> tuple[Any, list[Any]]:
        state = self.adapter.get_state()
        elements = self.adapter.dump_ui()
        if self.last_scene is not None:
            if state.scene and state.scene != self.last_scene:
                self._append_wait("wait_for_scene", "scene", state.scene)
            if self.auto_panel_waits:
                for panel in dict.fromkeys(state.active_panels):
                    if panel not in self.last_panels:
                        self._append_wait("wait_for_panel", "panel", panel)
        self.last_scene = state.scene
        self.last_panels = list(state.active_panels)
        return state, elements

    def _append_wait(self, op: str, key: str, value: str) -> None:
        last = self.steps[-1] if self.steps else {}
        if last.get("op") == op and last.get(key) == value and last.get("open", True):
            return
        self.steps.append({"op": op, key: value, "timeout_sec": 5.0})

    def _state_data(self) -> dict[str, Any]:
        state, elements = self._poll_state()
        return {"state": state.to_dict(), "elements": [element.to_dict() for element in elements]}

    def poll_state(self) -> dict[str, Any]:
        with self._lock:
            return self._state_data()

    def _status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                **self._state_data(),
                "steps": deepcopy(self.steps),
                "toml": self._render(),
                "output_path": str(self.out_path),
            }

    def _make_step(self, payload: dict[str, Any]) -> dict[str, Any]:
        op = payload.get("op")
        if op == "invoke":
            params = payload.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
            return _invoke_step(_required_text(payload, "action"), deepcopy(params))
        if op == "click_element":
            return {"op": op, "target": _required_text(payload, "target")}
        if op == "snapshot":
            return {"op": op, "label": payload.get("label") or f"snap_{len(self.steps) + 1}"}
        if op == "wait":
            return {"op": op, "seconds": float(payload.get("seconds", 1.0))}
        if op == "assert_scene":
            scene = payload.get("scene") or self.adapter.get_state().scene
            return {"op": op, "scene": _required_text({"scene": scene}, "scene")}
        if op in {"wait_for_scene", "wait_for_element"}:
            key = "scene" if op == "wait_for_scene" else "target"
            return {
                "op": op,
                key: _required_text(payload, key),
                "timeout_sec": float(payload.get("timeout_sec", 5.0)),
            }
        if op == "assert_no_errors":
            return {"op": op, "max_severity": payload.get("max_severity", "P0")}
        raise ValueError(f"Unsupported recorder operation: {op!r}")

    def record_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            recorded = None
            detail: Any = ""
            try:
                step = self._make_step(payload)
                _toml_value(step)
                op = step["op"]
                if op == "click_element":
                    _, elements = self._poll_state()
                    element = _find_element(elements, step["target"])
                    if element is None or not element.id:
                        raise ValueError(f"No clickable element with an ID matches {step['target']!r}")
                    detail = self.adapter.invoke_action("click", {"target_id": element.id})
                elif op == "invoke":
                    if self.last_scene is None:
                        self._poll_state()
                    detail = self.adapter.invoke_action(step["action"], step.get("params", {}))
                if isinstance(detail, dict) and detail.get("ok") is False:
                    return self._result(False, detail=detail)
                self.steps.append(step)
                recorded = step
                if op in {"click_element", "invoke"}:
                    self._poll_state()
            except Exception as exc:
                return self._result(False, recorded, str(exc))
            return self._result(True, recorded, detail)

    def _result(
        self, ok: bool, step: dict[str, Any] | None = None, detail: Any = ""
    ) -> dict[str, Any]:
        return {
            "ok": ok,
            "step": deepcopy(step),
            "steps": deepcopy(self.steps),
            "toml": self._render(),
            "detail": detail,
        }

    def undo(self) -> dict[str, Any]:
        with self._lock:
            return self._result(True, self.steps.pop() if self.steps else None)

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self.steps.clear()
            return self._result(True)

    def _render(self) -> str:
        return render_recorded_toml(
            self.steps, project_name=self.project_name, host=self.host, port=self.port
        )

    def to_toml(self) -> str:
        with self._lock:
            return self._render()

    def save(self, path: str | Path | None = None) -> Path:
        with self._lock:
            destination = self.out_path if path is None else Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(self._render(), encoding="utf-8", newline="\n")
            return destination


def _required_text(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


_WIN_RESERVED_RE = re.compile(
    r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)", re.IGNORECASE
)


def _is_windows_reserved(part: str) -> bool:
    stem = part.rstrip(" .")
    return bool(_WIN_RESERVED_RE.match(stem))


def _resolve_save_path(default: Path, requested: str) -> Path:
    path = Path(requested)
    if ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise PermissionError("out_path must stay inside the recorder output directory")
    if os.name == "nt" and any(
        ":" in part or _is_windows_reserved(part)
        for part in path.parts
        if part != path.anchor
    ):
        raise ValueError("out_path must be a regular TOML file path")
    directory = default.resolve().parent
    configured_directory = default.absolute().parent
    absolute_path = path.absolute()
    if absolute_path.is_relative_to(directory) or absolute_path.is_relative_to(configured_directory):
        candidate = absolute_path
    elif path.is_absolute():
        raise PermissionError("out_path must stay inside the recorder output directory")
    else:
        candidate = directory / path
    try:
        destination = candidate.resolve()
    except RuntimeError as exc:
        raise PermissionError("out_path could not be resolved safely") from exc
    if destination == directory or not destination.is_relative_to(directory):
        raise PermissionError("out_path must stay inside the recorder output directory")
    if path.suffix != ".toml" or destination.suffix != ".toml":
        raise ValueError("out_path must have a .toml suffix")
    return destination


class RecorderWebServer:
    """Serve the recorder console and its JSON API on the loopback interface."""

    def __init__(self, session: LiveRecorderSession, port: int = 0) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def _send(self, status: int, content_type: str, data: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, result: dict[str, Any], status: int = 200) -> None:
                self._send(status, "application/json", json.dumps(result).encode("utf-8"))

            def _allowed(self) -> bool:
                if is_allowed_local_request(self.headers, self.server.server_port):
                    return True
                raw_len = self.headers.get("Content-Length", "").strip()
                if raw_len.isascii() and raw_len.isdecimal():
                    length = int(raw_len)
                    if 0 < length <= 65536:
                        try:
                            self.rfile.read(length)
                        except OSError:
                            pass
                self._json({"ok": False, "detail": "Expected a local request"}, 403)
                return False

            def do_GET(self) -> None:
                if not self._allowed():
                    return
                path = urlsplit(self.path).path
                if path == "/":
                    try:
                        html = load_asset("recorder_web.html")
                    except FileNotFoundError:
                        html = "<!doctype html><title>OpenPlaytest Recorder</title>"
                        html += '<h1>OpenPlaytest Recorder</h1><a href="/api/status">Status</a>'
                    self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
                elif path == "/api/status":
                    try:
                        result = session._status()
                    except Exception as exc:
                        self._json({"ok": False, "detail": str(exc)}, 502)
                    else:
                        self._json(result)
                else:
                    self._json({"ok": False, "detail": "Unknown endpoint"}, 404)

            def do_POST(self) -> None:
                if not self._allowed():
                    return
                path = urlsplit(self.path).path
                if path not in {"/api/action", "/api/undo", "/api/clear", "/api/save"}:
                    self._json({"ok": False, "detail": "Unknown endpoint"}, 404)
                    return
                body, error_status, error_detail = read_json_body(self.rfile, self.headers)
                if error_status is not None:
                    self._json({"ok": False, "detail": error_detail}, error_status)
                    return
                try:
                    if path == "/api/action":
                        result = session.record_action(body)
                    elif path == "/api/undo":
                        result = session.undo()
                    elif path == "/api/clear":
                        result = session.clear()
                    else:
                        destination = None
                        if "out_path" in body:
                            try:
                                destination = _resolve_save_path(
                                    session.out_path, _required_text(body, "out_path")
                                )
                            except PermissionError as exc:
                                self._json({"ok": False, "detail": str(exc)}, 403)
                                return
                        saved = session.save(destination)
                        result = {"ok": True, "path": str(saved), "steps_count": len(session.steps)}
                except (TypeError, ValueError) as exc:
                    self._json({"ok": False, "detail": str(exc)}, 400)
                except OSError as exc:
                    self._json({"ok": False, "detail": str(exc)}, 500)
                else:
                    self._json(result)

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self._server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._serving = False
        self._closed = False

    def _run(self) -> None:
        try:
            self._server.serve_forever(poll_interval=0.1)
        finally:
            with self._lock:
                self._serving = False

    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Recorder server is closed")
            if self._serving:
                return
            thread = threading.Thread(target=self._run, daemon=True, name="openplaytest-recorder")
            thread.start()
            self._thread = thread
            self._serving = True

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._serving:
                self._server.shutdown()
            self._server.server_close()
            self._closed = True
        if self._thread is not None:
            self._thread.join()

    def serve_forever(self) -> None:
        with self._lock:
            if self._closed or self._serving:
                raise RuntimeError("Recorder server is closed or already running")
            self._serving = True
        self._run()

    def __enter__(self) -> RecorderWebServer:
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()
