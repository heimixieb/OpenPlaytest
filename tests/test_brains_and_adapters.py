"""Exercise semantic adapters and patrol brains over loopback."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openplaytest.adapters import L0BlackboxAdapter, L2AdapterClient, L2AdapterServer, build_adapter
from openplaytest.brains.base import PatrolContext
from openplaytest.brains.lumine2 import Lumine2Brain, Lumine2Client
from openplaytest.brains.mcp_server import PlaytestMCPServer
from openplaytest.config import (
    AdapterConfig,
    BlackboxConfig,
    BrainConfig,
    PlaytestConfig,
    load_config,
)
from openplaytest.core.blackbox import DualSideBlackbox, Watchdog
from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer
from openplaytest.core.input import DryRunInputDriver
from openplaytest.core.runner import build_runner
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.types import AdapterLevel, GameStateSnapshot, LogEvent, UIElement


class AdapterTests(unittest.TestCase):
    def test_l2_loopback_rpc_requires_token_and_round_trips_data(self) -> None:
        button = UIElement("journal", "button", "Journal", bounds=(1, 2, 3, 4))
        state = GameStateSnapshot(ts=1, scene="Town", position=(1, 2, 3), ui_tree=[button])
        event = LogEvent(2, "client", "ERROR", "Journal unavailable")
        pending: list[LogEvent] = []

        def invoke(params: dict) -> dict:
            pending.append(event)
            return {"ok": True, "received": params}

        def drain(_params: dict) -> dict:
            errors = list(pending)
            pending.clear()
            return {"errors": errors}

        server = L2AdapterServer(
            port=0,
            token="test-token",
            handlers={
                "get_state": lambda _: state,
                "dump_ui": lambda params: {"elements": [button] if params["max_depth"] else []},
                "invoke_action": invoke,
                "drain_errors": drain,
            },
        )
        server.start()
        self.addCleanup(server.stop)
        self.assertGreater(server.port, 0)

        unauthorized = L2AdapterClient(port=server.port, token="wrong-token", timeout_sec=2)
        self.addCleanup(unauthorized.close)
        self.assertFalse(unauthorized.connect(timeout_sec=2))
        with self.assertRaisesRegex(RuntimeError, "Invalid token"):
            unauthorized.invoke_action("click", {"target_id": "journal"})

        client = L2AdapterClient(port=server.port, token="test-token", timeout_sec=2)
        self.addCleanup(client.close)
        self.assertTrue(client.connect(timeout_sec=2))
        self.assertEqual(client.get_state(), state)
        self.assertEqual(client.dump_ui(), [button])
        self.assertEqual(client.dump_ui(max_depth=0), [])
        self.assertEqual(client.drain_errors(), [])
        self.assertEqual(
            client.invoke_action("click", {"target_id": "journal"}),
            {"ok": True, "received": {"action": "click", "target_id": "journal"}},
        )
        self.assertEqual(client.drain_errors(), [event])
        self.assertEqual(client.drain_errors(), [])

    def test_l0_adapter_and_factory(self) -> None:
        adapter = L0BlackboxAdapter()
        self.addCleanup(adapter.close)
        self.assertEqual(adapter.level, AdapterLevel.L0)
        self.assertTrue(adapter.connect())
        self.assertEqual(adapter.get_state().scene, "l0_blackbox")
        self.assertEqual(adapter.dump_ui(), [])
        self.assertFalse(adapter.invoke_action("click")["ok"])
        self.assertEqual(adapter.drain_errors(), [])
        for level in (AdapterLevel.L0, AdapterLevel.L1):
            with self.subTest(level=level):
                built = build_adapter(AdapterConfig(level=level))
                self.addCleanup(built.close)
                self.assertIsInstance(built, L0BlackboxAdapter)
                self.assertEqual(built.level, level)
        semantic = build_adapter(AdapterConfig(level=AdapterLevel.L2, port=12345, token="test"))
        self.addCleanup(semantic.close)
        self.assertIsInstance(semantic, L2AdapterClient)
        self.assertEqual((semantic.port, semantic.token), (12345, "test"))


class MCPServerTests(unittest.TestCase):
    def test_mcp_server_lists_and_calls_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server_log = Path(directory) / "server.log"
            server_log.write_text("[ERROR] rpc ignored\n", encoding="utf-8")
            blackbox = DualSideBlackbox(BlackboxConfig(), server_log_path=server_log)
            server = PlaytestMCPServer(L0BlackboxAdapter(), blackbox=blackbox)

            def request(method: str, params: dict | None = None) -> dict:
                response = server.handle_request(
                    {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
                )
                self.assertIsNotNone(response)
                self.assertEqual(response["jsonrpc"], "2.0")
                self.assertEqual(response["id"], 1)
                self.assertNotIn("error", response)
                return response["result"]

            def call(name: str) -> dict:
                result = request("tools/call", {"name": name, "arguments": {}})
                self.assertFalse(result.get("isError", False))
                (content,) = result["content"]
                self.assertEqual(content["type"], "text")
                return json.loads(content["text"])

            initialized = request("initialize", {"protocolVersion": "2024-11-05"})
            self.assertEqual(initialized["protocolVersion"], "2024-11-05")
            self.assertEqual(initialized["serverInfo"]["name"], "openplaytest")
            self.assertIn("tools", initialized["capabilities"])
            tools = request("tools/list")["tools"]
            self.assertCountEqual(
                [tool["name"] for tool in tools],
                [
                    "playtest_get_state",
                    "playtest_dump_ui",
                    "playtest_invoke_action",
                    "playtest_click",
                    "playtest_click_element",
                    "playtest_wait_for",
                    "playtest_move_keys",
                    "playtest_capture",
                    "playtest_drain_findings",
                    "playtest_restart_client",
                    "playtest_export_agent_brief",
                ],
            )
            self.assertEqual(call("playtest_get_state")["scene"], "l0_blackbox")
            self.assertEqual(call("playtest_dump_ui")["elements"], [])
            (finding,) = call("playtest_drain_findings")["findings"]
            self.assertEqual(finding["category"], "server_error")
            self.assertEqual(finding["sample_message"], "[ERROR] rpc ignored")


class Lumine2Tests(unittest.TestCase):
    def test_http_actions_reach_the_dry_run_driver_and_recorder(self) -> None:
        requests: list[tuple[str, str, dict | None]] = []
        action_text = "<mouse>4 -2 1</mouse>\n<keys>W | W | | Spacebar | | Enter</keys>"

        class Handler(BaseHTTPRequestHandler):
            def send_json(self, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                requests.append(("GET", self.path, None))
                if self.path == "/health":
                    self.send_json({"ready": True})
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(("POST", self.path, body))
                if self.path == "/reset":
                    self.send_json({"ok": True})
                elif self.path == "/v1/chat/completions":
                    self.send_json({"choices": [{"message": {"content": action_text}}]})
                else:
                    self.send_error(404)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        class SyntheticAdapter(L0BlackboxAdapter):
            def get_state(self) -> GameStateSnapshot:
                state = super().get_state()
                state.extra["synthetic_rgb"] = (40, 80, 120)
                return state

        cfg = PlaytestConfig(
            brain=BrainConfig(kind="lumine2", lumine2_goal="Open Journal", lumine2_max_steps=2)
        )
        driver = DryRunInputDriver(sleep_fn=lambda _: None)
        recorder = RingBufferRecorder()
        with (
            tempfile.TemporaryDirectory() as directory,
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
            patch.dict(os.environ, {"no_proxy": "127.0.0.1"}),
            patch("openplaytest.brains.lumine2.sleep"),
        ):
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
            )
            thread.start()
            try:
                client = Lumine2Client(
                    f"http://127.0.0.1:{server.server_port}", model="test-model", timeout_sec=2
                )
                context = PatrolContext(
                    config=cfg,
                    runner=build_runner(cfg.runner),
                    adapter=SyntheticAdapter(),
                    input_driver=driver,
                    capturer=ScreenCapturer(width=8, height=8),
                    recorder=recorder,
                    blackbox=DualSideBlackbox(cfg.blackbox),
                    sentinels=SentinelEngine(cfg.sentinels),
                    watchdog=Watchdog(),
                    output_dir=Path(directory),
                )
                steps = Lumine2Brain(client).run(context)
            finally:
                server.shutdown()
                thread.join(timeout=3.0)
                self.assertFalse(thread.is_alive())

        self.assertEqual([step.name for step in steps], ["lumine2_health", "lumine2_explore_loop"])
        self.assertTrue(all(step.ok for step in steps), [step.detail for step in steps])
        self.assertEqual(steps[1].data["steps_completed"], 2)
        self.assertEqual(
            [(method, path) for method, path, _ in requests],
            [
                ("GET", "/health"),
                ("POST", "/reset"),
                ("POST", "/v1/chat/completions"),
                ("POST", "/v1/chat/completions"),
            ],
        )
        self.assertEqual(requests[1][2], {})
        for _, _, payload in requests[2:]:
            self.assertEqual(payload["model"], "test-model")
            goal, image = payload["messages"][1]["content"]
            self.assertEqual(goal, {"type": "text", "text": "Open Journal"})
            header, encoded = image["image_url"]["url"].split(",", 1)
            self.assertEqual(header, "data:image/png;base64")
            self.assertTrue(base64.b64decode(encoded).startswith(b"\x89PNG\r\n\x1a\n"))

        expected_payload = {
            "dx": 4,
            "dy": -2,
            "wheel": 1,
            "key_chunks": [["w"], ["w"], [], ["space"], [], ["enter"]],
            "step_ms": 200,
        }
        actions = recorder.recent_actions()
        self.assertEqual([entry["type"] for entry in actions], ["lumine2_chunk"] * 2)
        self.assertEqual([entry["payload"] for entry in actions], [expected_payload] * 2)
        self.assertEqual(
            driver.history,
            [
                {"type": "move_mouse", "dx": 4, "dy": -2},
                {"type": "wheel", "delta": 1},
                {"type": "key_down", "key": "w"},
                {"type": "key_up", "key": "w"},
                {"type": "key_down", "key": "space"},
                {"type": "key_up", "key": "space"},
                {"type": "key_down", "key": "enter"},
                {"type": "key_up", "key": "enter"},
            ] * 2,
        )


class ConfigTests(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 11), "Reading .toml requires Python 3.11+ tomllib")
    def test_load_all_example_toml_configs(self) -> None:
        config_dir = Path(__file__).resolve().parents[1] / "examples" / "configs"
        paths = sorted(config_dir.glob("*.toml"))
        self.assertEqual(
            {path.stem for path in paths},
            {
                "godot4_sample", "l0_quickstart", "l2_demo_patrol", "long_patrol",
                "lumine2_explore", "multi_client_stress", "unity_sample",
            },
        )
        with patch.dict(
            os.environ,
            {
                "OPENPLAYTEST_ADAPTER_TOKEN": "test-token",
                "OPENPLAYTEST_LUMINE2_URL": "http://127.0.0.1:12345",
            },
        ):
            for path in paths:
                with self.subTest(config=path.name):
                    if sys.version_info < (3, 11):
                        with self.assertRaisesRegex(RuntimeError, "requires Python 3.11"):
                            load_config(path)
                        continue
                    config = load_config(path)
                    self.assertIsInstance(config, PlaytestConfig)
                    self.assertTrue(config.project_name)
                    self.assertIsInstance(config.adapter.level, AdapterLevel)
                    self.assertEqual(config.adapter.token, "test-token")
                    self.assertEqual(config.brain.lumine2_base_url, "http://127.0.0.1:12345")
