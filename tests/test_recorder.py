from __future__ import annotations

import json
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from openplaytest.adapters import L2AdapterClient, L2AdapterServer
from openplaytest.config import load_config
from openplaytest.core.recorder import (
    LiveRecorderSession,
    RecorderWebServer,
    extract_steps_from_repro,
    record_from_repro,
    render_recorded_toml,
)
from openplaytest.scaffold import validate_config_file
from openplaytest.types import AdapterLevel


class OfflineRecorderTests(unittest.TestCase):
    def test_extract_and_write_repro(self) -> None:
        trace = [
            ("move_keys_tick", {"key_chunks": [["w", "shift"]] * 6, "step_ms": 200}),
            ("move_keys_tick", {"keys": ["shift", "w"], "seconds": 0.15}),
            ("click_element", {"op": "click_element", "target": "btn_bag"}),
            ("click", {"target_id": "btn_bag", "x": 10, "y": 20}),
            ("invoke_action", {"action": "equip", "params": {"item": "helmet"}}),
            ("invoke", {"action": "close_bag", "params": {}}),
            ("wait", {"seconds": 0.125}),
            ("wait", {"seconds": 0.25}),
            ("snapshot", {"label": "inventory"}),
            ("wait", {"seconds": 0.01}),
            ("scene_change", {"scene": "camp"}),
            ("click", {"x": 8, "y": 4}),
            ("wait_for_state", {"path": "extra.ready", "equals": True}),
            ("move_keys", {"op": "move_keys", "keys": ["s"], "seconds": 0.25}),
            ("move_keys_tick", {"key_chunks": [["s"]] * 6, "step_ms": 200}),
            ("move_keys_tick", {"key_chunks": [["s"]] * 6, "step_ms": 50}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            clip = run / "clips" / "case"
            clip.mkdir(parents=True)
            repro = clip / "repro.jsonl"
            rows = [json.dumps({"ts": i, "type": op, "payload": payload})
                    for i, (op, payload) in enumerate(trace)]
            repro.write_text("\n".join(reversed(rows)), encoding="utf-8")

            steps, source = extract_steps_from_repro(run)
            self.assertEqual(source, repro)
            self.assertEqual(steps, [
                {"op": "move_keys", "keys": ["shift", "w"], "seconds": 0.35},
                {"op": "click_element", "target": "btn_bag"},
                {"op": "invoke", "action": "equip", "params": {"item": "helmet"}},
                {"op": "invoke", "action": "close_bag"},
                {"op": "wait", "seconds": 0.375},
                {"op": "snapshot", "label": "inventory"},
                {"op": "wait_for_scene", "scene": "camp", "timeout_sec": 5.0},
                {"op": "invoke", "action": "click", "params": {"x": 8, "y": 4}},
                {"op": "wait_for_state", "path": "extra.ready", "equals": True},
                {"op": "move_keys", "keys": ["s"], "seconds": 0.25},
            ])
            unmerged, _ = extract_steps_from_repro(clip, merge_moves=False)
            self.assertEqual([step["seconds"] for step in unmerged[:2]], [0.2, 0.15])

            destination = run / "recorded.toml"
            toml, recorded, recorded_source = record_from_repro(repro, destination)
            self.assertEqual(destination.read_text(encoding="utf-8"), toml)
            self.assertEqual(recorded, steps)
            self.assertEqual(recorded_source, source)

    @unittest.skipUnless(sys.version_info >= (3, 11), "TOML config loading requires Python 3.11")
    def test_render_toml_round_trip(self) -> None:
        import tomllib

        project = '测试 "recording" 🐟\nline\x7f'
        client_cmd = [r"C:\Games\Play.exe", "--windowed"]
        steps = [
            {"op": "invoke", "action": "click", "params": {
                "target_id": "btn_bag",
                "metadata.v2": {"values": [True, 7, 1.25, "line\tbreak"]},
            }},
            {"op": "move_keys", "keys": ["w", "shift"], "seconds": 1.5},
        ]
        toml = render_recorded_toml(steps, project_name=project, client_cmd=client_cmd, port=19732)
        parsed = tomllib.loads(toml)
        self.assertEqual(parsed["brain"]["script_steps"], steps)
        self.assertEqual(parsed["report"]["output_dir"], "runs")
        self.assertEqual(tomllib.loads(render_recorded_toml([]))["brain"]["script_steps"], [])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "openplaytest.toml"
            path.write_text(toml, encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.project_name, project)
            self.assertEqual(config.runner.client_cmd, client_cmd)
            self.assertEqual(config.adapter.level, AdapterLevel.L2)
            self.assertEqual(config.adapter.port, 19732)
            self.assertEqual(config.brain.script_steps, steps)
            validation = validate_config_file(path)
            self.assertTrue(validation["ok"], validation["errors"])


class LiveRecorderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = {"scene": "town", "active_panels": []}
        self.calls: list[dict[str, Any]] = []
        button = {"id": "btn_bag", "role": "button", "name": "Bag"}

        def invoke(params: dict[str, Any]) -> dict[str, Any]:
            self.calls.append(params)
            if params == {"action": "click", "target_id": "btn_bag"}:
                self.state.update(scene="inventory", active_panels=["bag"])
                return {"ok": True}
            return {"ok": False, "detail": "unknown action"}

        server = L2AdapterServer(port=0, handlers={
            "get_state": lambda _: self.state,
            "dump_ui": lambda _: {"elements": [button]},
            "invoke_action": invoke,
        })
        server.start()
        self.addCleanup(server.stop)
        client = L2AdapterClient(port=server.port, timeout_sec=2)
        self.addCleanup(client.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.session = LiveRecorderSession(
            client, port=server.port, out_path=Path(directory.name) / "openplaytest.toml"
        )

    def test_session_records_transition_assertions_and_save(self) -> None:
        self.session.auto_panel_waits = True
        clicked = self.session.record_action({"op": "click_element", "target": "Bag"})
        self.assertTrue(clicked["ok"], clicked["detail"])
        self.assertEqual(self.calls, [{"action": "click", "target_id": "btn_bag"}])
        self.assertEqual(clicked["steps"], [
            {"op": "click_element", "target": "Bag"},
            {"op": "wait_for_scene", "scene": "inventory", "timeout_sec": 5.0},
            {"op": "wait_for_panel", "panel": "bag", "timeout_sec": 5.0},
        ])
        self.assertEqual(self.session.poll_state()["state"]["scene"], "inventory")
        self.assertEqual(self.session.steps, clicked["steps"])

        assertion = self.session.record_action({"op": "assert_scene"})
        self.assertEqual(assertion["step"], {"op": "assert_scene", "scene": "inventory"})
        no_errors = self.session.record_action({"op": "assert_no_errors"})
        self.assertEqual(no_errors["step"], {"op": "assert_no_errors", "max_severity": "P0"})
        saved_steps = self.session.undo()["steps"]
        self.assertEqual(saved_steps, assertion["steps"])

        failure = self.session.record_action({"op": "invoke", "action": "unknown"})
        self.assertFalse(failure["ok"])
        self.assertEqual(failure["steps"], saved_steps)
        path = self.session.save()
        self.assertEqual(path, self.session.out_path)
        self.assertEqual(path.read_text(encoding="utf-8"), self.session.to_toml())

    def test_web_endpoints(self) -> None:
        with RecorderWebServer(self.session, port=0) as web:
            self.assertEqual(web.url, f"http://127.0.0.1:{web.port}")
            connection = HTTPConnection("127.0.0.1", web.port, timeout=2)

            def request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
                headers = {"Origin": web.url} if method == "POST" else {}
                if body is not None:
                    headers["Content-Type"] = "application/json"
                connection.request(method, path, None if body is None else json.dumps(body), headers)
                response = connection.getresponse()
                content = response.read()
                self.assertEqual(response.status, 200, content)
                return json.loads(content) if path.startswith("/api/") else content

            try:
                self.assertTrue(request("GET", "/"))
                status = request("GET", "/api/status")
                self.assertTrue(status["ok"])
                self.assertEqual(status["state"]["scene"], "town")
                self.assertEqual(status["elements"][0]["id"], "btn_bag")
                self.assertEqual(status["steps"], [])
                self.assertEqual(status["output_path"], str(self.session.out_path))

                recorded = request("POST", "/api/action", {"op": "snapshot"})
                self.assertTrue(recorded["ok"])
                self.assertEqual(recorded["step"], {"op": "snapshot", "label": "snap_1"})
                self.assertEqual(request("POST", "/api/undo")["steps"], [])

                recorded = request("POST", "/api/action", {"op": "wait", "seconds": 1.5})
                path = self.session.out_path.with_name("web-recording.toml")
                saved = request("POST", "/api/save", {"out_path": str(path)})
                self.assertEqual(saved, {"ok": True, "path": str(path), "steps_count": 1})
                self.assertEqual(path.read_text(encoding="utf-8"), recorded["toml"])
                self.assertEqual(request("POST", "/api/clear")["steps"], [])

                baseline = request("POST", "/api/poll_waits")
                self.state["scene"] = "inventory"
                status = request("GET", "/api/status")
                self.assertEqual(status["state"]["scene"], "inventory")
                self.assertEqual(status["steps"], [])
                self.assertEqual(status["version"], baseline["version"])
                self.assertEqual(self.session.steps, [])
                waits = request("POST", "/api/poll_waits")
                self.assertEqual(
                    waits["steps"],
                    [{"op": "wait_for_scene", "scene": "inventory", "timeout_sec": 5.0}],
                )
            finally:
                connection.close()
