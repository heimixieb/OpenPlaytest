"""Convert reproduction traces or live L2 actions into scripted playtests."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from openplaytest.brains.scripted import _find_element
from openplaytest.core.local_http import (
    BoundedLocalHTTPServer,
    guard_request,
    read_json_body,
    send_console_html,
    send_json_response,
)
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


def _toml_string(value: str, *, allow_del: bool = False) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("TOML strings must be valid UTF-8") from exc
    if re.search(r"[\x00-\x07\x0b\x0e-\x1f]", value) or (not allow_del and "\x7f" in value):
        raise ValueError("TOML strings contain an invalid control character")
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


_EMPTY_STEPS = "\nscript_steps = []"
_TOML_FOOTER = '\n\n[report]\noutput_dir = "runs"\n'


def _toml_header(
    *,
    project_name: str = "Recorded Playtest",
    host: str = "127.0.0.1",
    port: int = 19731,
    adapter_level: str = "L2",
    client_cmd: list[str] | None = None,
) -> str:
    return "\n".join([
        f"project_name = {_toml_string(project_name, allow_del=True)}",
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
    ])


def _toml_step(step: dict[str, Any]) -> str:
    return "\n\n[[brain.script_steps]]" + "".join(
        f"\n{_toml_key(key)} = {_toml_value(value)}" for key, value in step.items()
    )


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
    header = _toml_header(
        project_name=project_name, host=host, port=port,
        adapter_level=adapter_level, client_cmd=client_cmd,
    )
    return header + ("".join(map(_toml_step, steps)) if steps else _EMPTY_STEPS) + _TOML_FOOTER


def _write_toml(destination: Path, toml: str) -> None:
    data = toml.encode("utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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
        _write_toml(Path(out_path), toml)
    return toml, steps, source


@dataclass(frozen=True)
class _RecordedStep:
    step: dict[str, Any]
    toml: str
    toml_bytes: int
    payload_bytes: int
    version: int


class LiveRecorderSession:
    """Collect scripted steps while driving a connected L2 adapter."""

    max_steps = 2000
    max_session_bytes = 2 * 1024 * 1024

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
        self._steps: list[_RecordedStep] = []
        self.version = 0
        self._last_reset_version = 0
        self._header = _toml_header(project_name=project_name, host=host, port=port)
        self._base_toml_bytes = len((self._header + _TOML_FOOTER).encode("utf-8"))
        if self._base_toml_bytes + len(_EMPTY_STEPS) > self.max_session_bytes:
            raise ValueError("Recorder session exceeds the TOML byte limit")
        self._toml_bytes = 0
        self._payload_bytes = 0
        self._preview_cache: tuple[int, str] | None = None
        self.last_scene: str | None = None
        self.last_panels: list[str] = []
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()

    @property
    def steps(self) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy([entry.step for entry in self._steps])

    def _prepare_steps(self, steps: list[dict[str, Any]]) -> list[_RecordedStep]:
        if len(self._steps) + len(steps) > self.max_steps:
            raise ValueError("Recorder session exceeds the step limit")
        entries = []
        toml_bytes, payload_bytes = self._toml_bytes, self._payload_bytes
        for step in steps:
            toml = _toml_step(step)
            entry = _RecordedStep(
                step, toml, len(toml.encode("utf-8")),
                len(json.dumps(step, allow_nan=False)) + 2,
                self.version + 1,
            )
            toml_bytes += entry.toml_bytes
            payload_bytes += entry.payload_bytes
            if (self._base_toml_bytes + toml_bytes > self.max_session_bytes
                    or payload_bytes > self.max_session_bytes):
                raise ValueError("Recorder session exceeds the byte limit")
            entries.append(entry)
        return entries

    def _append_steps(self, entries: list[_RecordedStep]) -> None:
        if entries:
            self._steps.extend(entries)
            self._toml_bytes += sum(entry.toml_bytes for entry in entries)
            self._payload_bytes += sum(entry.payload_bytes for entry in entries)
            self.version += 1

    def _record_waits(self, state: Any, previous_scene: str | None, previous_panels: list[str]) -> None:
        waits = []
        panels = list(state.active_panels)
        if previous_scene is not None:
            if state.scene and state.scene != previous_scene:
                waits.append({"op": "wait_for_scene", "scene": state.scene, "timeout_sec": 5.0})
            if self.auto_panel_waits:
                waits.extend(
                    {"op": "wait_for_panel", "panel": panel, "timeout_sec": 5.0}
                    for panel in dict.fromkeys(panels) if panel not in previous_panels
                )
        if waits and self._steps:
            first, last = waits[0], self._steps[-1].step
            key = "scene" if first["op"] == "wait_for_scene" else "panel"
            if last.get("op") == first["op"] and last.get(key) == first[key] and last.get("open", True):
                waits.pop(0)
        self._append_steps(self._prepare_steps(waits))
        self.last_scene = state.scene
        self.last_panels = panels

    def _state_data(self) -> dict[str, Any]:
        return {
            "state": self.adapter.get_state().to_dict(),
            "elements": [element.to_dict() for element in self.adapter.dump_ui()],
        }

    def poll_state(self) -> dict[str, Any]:
        with self._lock:
            return self._state_data()

    def _status(self, *, light: bool = False, since_version: int | None = None) -> dict[str, Any]:
        with self._lock:
            payload = {
                "ok": True,
                **self._state_data(),
                "output_path": str(self.out_path),
            }
            preview = self._attach_snapshot(payload, light=light, since_version=since_version)
        return self._finish_snapshot(payload, preview)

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
            return {"op": op, "label": payload.get("label") or f"snap_{len(self._steps) + 1}"}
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
            result = self._record_action(payload)
            preview = self._attach_snapshot(result)
        return self._finish_snapshot(result, preview)

    def _record_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        detail: Any = ""
        previous_scene, previous_panels = self.last_scene, self.last_panels
        try:
            step = deepcopy(self._make_step(payload))
            entries = self._prepare_steps([step])
            op = step["op"]
            if op in {"click_element", "invoke"} and previous_scene is None:
                try:
                    before = self.adapter.get_state()
                    previous_scene, previous_panels = before.scene, list(before.active_panels)
                except Exception:
                    pass  # A missing baseline only prevents automatic wait detection.
            if op == "click_element":
                element = _find_element(self.adapter.dump_ui(), step["target"])
                if element is None or not element.id:
                    raise ValueError(f"No clickable element with an ID matches {step['target']!r}")
                _toml_string(element.id)
                detail = self.adapter.invoke_action("click", {"target_id": element.id})
            elif op == "invoke":
                detail = self.adapter.invoke_action(step["action"], deepcopy(step.get("params", {})))
        except Exception as exc:
            return {"ok": False, "action_ok": False, "step": None, "detail": str(exc)}
        if isinstance(detail, dict) and detail.get("ok") is False:
            return {
                "ok": False, "action_ok": False, "step": None, "detail": detail,
                "error": detail.get("error") or detail.get("detail") or "Action failed",
            }

        self._append_steps(entries)
        result = {"ok": True, "action_ok": True, "step": step, "detail": detail}
        if op in {"click_element", "invoke"}:
            try:
                state = self.adapter.get_state()
                result.update(
                    state=state.to_dict(),
                    elements=[element.to_dict() for element in self.adapter.dump_ui()],
                    refresh_ok=True,
                )
            except Exception as exc:
                result.update(refresh_ok=False, refresh_error=str(exc))
            else:
                try:
                    self._record_waits(state, previous_scene, previous_panels)
                except (TypeError, ValueError) as exc:
                    result["wait_error"] = str(exc)
        return result

    def poll_waits(self) -> dict[str, Any]:
        with self._lock:
            state = self.adapter.get_state()
            result = {"ok": True, "state": state.to_dict()}
            self._record_waits(state, self.last_scene, self.last_panels)
            preview = self._attach_snapshot(result)
        return self._finish_snapshot(result, preview)

    def _attach_snapshot(
        self, payload: dict[str, Any], *, light: bool = False, since_version: int | None = None,
    ) -> str | tuple[str, ...] | None:
        payload.update(steps_count=len(self._steps), version=self.version, seq=self.version)
        if since_version is not None:
            reset = not self._last_reset_version <= since_version <= self.version
            offset = 0 if reset else bisect_right(
                self._steps, since_version, key=lambda entry: entry.version
            )
            payload.update(
                steps_offset=offset, steps_reset=reset,
                steps=[entry.step for entry in self._steps[offset:]],
            )
        elif not light:
            payload["steps"] = [entry.step for entry in self._steps]
        if light or since_version == self.version:
            return None
        return self._preview_snapshot()

    def _preview_snapshot(self) -> str | tuple[str, ...]:
        if self._preview_cache is not None and self._preview_cache[0] == self.version:
            return self._preview_cache[1]
        return tuple(entry.toml for entry in self._steps)

    def _render_preview(self, version: int, preview: str | tuple[str, ...]) -> str:
        if isinstance(preview, str):
            return preview
        toml = self._header + ("".join(preview) if preview else _EMPTY_STEPS) + _TOML_FOOTER
        with self._lock:
            if self.version == version:
                self._preview_cache = (version, toml)
        return toml

    def _finish_snapshot(
        self, payload: dict[str, Any], preview: str | tuple[str, ...] | None,
    ) -> dict[str, Any]:
        if "step" in payload:
            payload["step"] = deepcopy(payload["step"])
        if "steps" in payload:
            payload["steps"] = deepcopy(payload["steps"])
        if preview is not None:
            payload["toml"] = self._render_preview(payload["version"], preview)
        return payload

    def undo(self) -> dict[str, Any]:
        with self._lock:
            step = None
            if self._steps:
                entry = self._steps.pop()
                step = entry.step
                self._toml_bytes -= entry.toml_bytes
                self._payload_bytes -= entry.payload_bytes
                self.version += 1
                self._last_reset_version = self.version
            result = {"ok": True, "step": step, "detail": ""}
            preview = self._attach_snapshot(result)
        return self._finish_snapshot(result, preview)

    def clear(self) -> dict[str, Any]:
        with self._lock:
            if self._steps:
                self._steps.clear()
                self._toml_bytes = self._payload_bytes = 0
                self.version += 1
                self._last_reset_version = self.version
            result = {"ok": True, "step": None, "detail": ""}
            preview = self._attach_snapshot(result)
        return self._finish_snapshot(result, preview)

    def to_toml(self) -> str:
        with self._lock:
            version, preview = self.version, self._preview_snapshot()
        return self._render_preview(version, preview)

    def save(self, path: str | Path | None = None) -> Path:
        return self._save_with_count(path)[0]

    def _save_with_count(self, path: str | Path | None = None) -> tuple[Path, int]:
        with self._save_lock:
            destination = self.out_path if path is None else Path(path)
            with self._lock:
                count, version, preview = len(self._steps), self.version, self._preview_snapshot()
            _write_toml(destination, self._render_preview(version, preview))
            return destination, count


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

            def do_GET(self) -> None:
                if not guard_request(self):
                    return
                url = urlsplit(self.path)
                if url.path == "/":
                    try:
                        html = load_asset("recorder_web.html")
                    except FileNotFoundError:
                        html = "<!doctype html><title>OpenPlaytest Recorder</title>"
                        html += '<h1>OpenPlaytest Recorder</h1><a href="/api/status">Status</a>'
                    send_console_html(self, html)
                elif url.path == "/api/status":
                    query = parse_qs(url.query, keep_blank_values=True)
                    light = query.get("light", query.get("lightweight", [""]))[0].casefold() in {
                        "1", "true", "yes", "on",
                    }
                    versions = query.get("since_version")
                    since_version = None
                    if versions is not None:
                        try:
                            if len(versions) != 1 or not versions[0].isascii() or not versions[0].isdecimal():
                                raise ValueError
                            since_version = int(versions[0])
                        except ValueError:
                            send_json_response(
                                self, {"ok": False, "detail": "Expected a nonnegative since_version"}, 400
                            )
                            return
                    try:
                        result = session._status(light=light, since_version=since_version)
                    except Exception as exc:
                        send_json_response(self, {"ok": False, "detail": str(exc)}, 502)
                    else:
                        send_json_response(self, result)
                else:
                    send_json_response(self, {"ok": False, "detail": "Unknown endpoint"}, 404)

            def do_POST(self) -> None:
                if not guard_request(self, is_write=True):
                    return
                path = urlsplit(self.path).path
                if path not in {"/api/action", "/api/undo", "/api/clear", "/api/poll_waits", "/api/save"}:
                    send_json_response(
                        self, {"ok": False, "detail": "Unknown endpoint"}, 404, close_connection=True
                    )
                    return
                body, error_status, error_detail = read_json_body(
                    self.rfile, self.headers, require_json=True,
                    allow_bodyless=path in {"/api/undo", "/api/clear", "/api/poll_waits"},
                )
                if error_status is not None:
                    send_json_response(
                        self, {"ok": False, "detail": error_detail}, error_status, close_connection=True
                    )
                    return
                try:
                    if path == "/api/action":
                        result = session.record_action(body)
                    elif path == "/api/undo":
                        result = session.undo()
                    elif path == "/api/clear":
                        result = session.clear()
                    elif path == "/api/poll_waits":
                        result = session.poll_waits()
                    else:
                        destination = None
                        if "out_path" in body:
                            destination = _resolve_save_path(
                                session.out_path, _required_text(body, "out_path")
                            )
                        saved, count = session._save_with_count(destination)
                        result = {"ok": True, "path": str(saved), "steps_count": count}
                except PermissionError as exc:
                    send_json_response(self, {"ok": False, "detail": str(exc)}, 403)
                except (TypeError, ValueError) as exc:
                    send_json_response(self, {"ok": False, "detail": str(exc)}, 400)
                except Exception as exc:
                    send_json_response(self, {"ok": False, "detail": str(exc)}, 500)
                else:
                    send_json_response(self, result)

        self._server = BoundedLocalHTTPServer(("127.0.0.1", port), Handler)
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
