import json
import unittest
from unittest.mock import Mock, call, patch

import openplaytest
from openplaytest.brains.mcp_server import PlaytestMCPServer

VERSIONS = ["2026-07-28", "2025-11-25", "2024-11-05"]
MODERN_META = {"io.modelcontextprotocol/protocolVersion": VERSIONS[0]}


class MCPDualStackTests(unittest.TestCase):
    def setUp(self):
        self.adapter = Mock(spec=["get_state", "dump_ui", "connect"])
        self.server = PlaytestMCPServer(self.adapter)

    def request(self, method, params=None, **fields):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, **fields}
        if params is not None:
            request["params"] = params
        return self.server.handle_request(request)

    def call(self, name, arguments=None):
        response = self.request(
            "tools/call", {"name": f"playtest_{name}", "arguments": arguments or {}}
        )
        result = response["result"]
        return json.loads(result["content"][0]["text"]), result.get("isError", False)

    def test_discover_without_initialize(self):
        response = self.request("server/discover")
        self.assertEqual(response["id"], 1)
        result = response["result"]
        self.assertEqual(result["protocolVersions"], VERSIONS)
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        self.assertIn("playtest_get_state", result["instructions"])
        self.assertEqual(result["ttlMs"], 300000)
        self.assertEqual(result["cacheScope"], "client")
        self.assertEqual(
            result["_meta"],
            {"serverInfo": {"name": "openplaytest", "version": openplaytest.__version__}},
        )

    def test_tools_without_initialize_accept_both_metadata_locations(self):
        self.adapter.get_state.return_value.to_dict.return_value = {"scene": "lobby"}
        for params, fields in (({"_meta": MODERN_META}, {}), ({}, {"_meta": MODERN_META})):
            with self.subTest(params=params, fields=fields):
                tools = self.request("tools/list", params, **fields)["result"]["tools"]
                by_name = {tool["name"]: tool["inputSchema"] for tool in tools}
                self.assertEqual(len(by_name), 11)
                self.assertEqual(by_name["playtest_click_element"]["required"], ["target"])
                self.assertEqual(by_name["playtest_wait_for"]["required"], [])
                self.assertEqual(by_name["playtest_move_keys"]["required"], ["keys", "seconds"])
                response = self.request(
                    "tools/call", {"name": "playtest_get_state", **params}, **fields
                )
                content = response["result"]["content"][0]
                self.assertEqual(json.loads(content["text"]), {"scene": "lobby"})

    def test_version_negotiation_and_legacy_initialized_notification(self):
        with patch.object(openplaytest, "__version__", "0.4.0-test"):
            for version in VERSIONS + ["unsupported"]:
                with self.subTest(version=version):
                    result = self.request("initialize", {"protocolVersion": version})["result"]
                    self.assertEqual(
                        result["protocolVersion"], version if version in VERSIONS else VERSIONS[0]
                    )
                    self.assertEqual(result["capabilities"], {"tools": {}})
                    self.assertEqual(
                        result["serverInfo"], {"name": "openplaytest", "version": "0.4.0-test"}
                    )
            self.request("initialize", {"protocolVersion": "2024-11-05"})
            self.assertIsNone(self.server.handle_request({
                "jsonrpc": "2.0", "method": "notifications/initialized",
            }))
            self.assertEqual(len(self.request("tools/list")["result"]["tools"]), 11)

    def test_unsupported_request_version_does_not_change_following_requests(self):
        response = self.request(
            "tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "unknown"}}
        )
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("tools", self.request("tools/list")["result"])

    def test_restart_rebinds_capturer_and_reconnects_adapter(self):
        self.server.runner = Mock()
        self.server.capturer = Mock(spec=["rebind_target"])
        self.server.runner.restart_client.return_value = {"ok": True, "client_pid": 1234}
        self.adapter.connect.return_value = True
        self.assertEqual(self.call("restart_client"), ({"ok": True, "client_pid": 1234}, False))
        self.server.capturer.rebind_target.assert_called_once_with(target_pid=1234)
        self.adapter.connect.assert_called_once_with()

        self.server.runner.restart_client.return_value = {"ok": False, "client_pid": None}
        self.assertTrue(self.call("restart_client")[1])
        self.server.capturer.rebind_target.assert_called_once()
        self.adapter.connect.assert_called_once()

    def test_dump_ui_filters_by_role_depth_visibility_and_limit(self):
        root = Mock()
        root.to_dict.return_value = {
            "id": "menu", "role": "panel", "children": [
                {"id": "resume", "name": "MENU resume", "role": "button"},
                {"id": "exit", "text": "Exit menu", "role": "button"},
                {"id": "menu-hidden", "role": "button", "visible": False},
                {"id": "menu-label", "role": "label"},
            ],
        }
        self.adapter.dump_ui.return_value = [root, {"id": "menu-deep", "role": "button", "depth": 2}]
        result, is_error = self.call("dump_ui", {
            "filter": "menu", "role": "button", "max_depth": 1, "visible_only": True, "limit": 1,
        })
        self.assertFalse(is_error)
        self.assertEqual(result, {
            "elements": [{"id": "resume", "name": "MENU resume", "role": "button"}],
            "total_elements": 2,
            "returned_elements": 1,
            "truncated": True,
        })
        result, _ = self.call("dump_ui", {"filter": "panel"})
        self.assertEqual([element["id"] for element in result["elements"]], ["menu"])

    def test_click_element_prefers_exact_match_and_uses_adapter(self):
        self.adapter.dump_ui.return_value = [
            {"id": "play-again", "role": "button"},
            {"id": "play-label", "name": "Play", "role": "label"},
            {"id": "play-hidden", "name": "Play", "role": "button", "visible": False},
            {"id": "start", "text": "Play", "role": "button"},
        ]
        self.adapter.click_element = Mock(return_value=True)
        self.server.input_driver = Mock()
        result, is_error = self.call("click_element", {"target": "PLAY", "role": "button"})
        self.assertFalse(is_error)
        self.assertEqual(result["element"], "start")
        self.adapter.click_element.assert_called_once_with("start")
        self.server.input_driver.click.assert_not_called()

    def test_click_element_falls_back_to_center_and_reports_missing_target(self):
        self.adapter.dump_ui.return_value = [{"id": "play", "bounds": [10, 20, 30, 40]}]
        self.server.input_driver = Mock()
        result, is_error = self.call("click_element", {"target": "play", "timeout_sec": 0})
        self.assertTrue(result["ok"])
        self.assertFalse(is_error)
        self.server.input_driver.click.assert_called_once_with(25, 40, "left")
        self.assertTrue(self.call("click_element", {"target": "missing", "timeout_sec": 0})[1])
        self.server.input_driver.click.assert_called_once()

    def test_wait_for_polls_until_all_conditions_match(self):
        panel = {"extra": {"open_panels": ["inventory"]}}
        self.adapter.get_state.return_value.to_dict.side_effect = [
            {"scene": "lobby", **panel},  # Scene alone fails.
            {"scene": "game"},          # Panel alone fails.
            {"scene": "game", **panel}, # Element alone fails.
            {"scene": "game", **panel},
        ]
        equip = [{"id": "equip"}]

        def elements_for_round():
            return [] if self.adapter.get_state.call_count == 3 else equip

        self.adapter.dump_ui.side_effect = elements_for_round
        with (
            patch("openplaytest.brains.mcp_server.time.monotonic", side_effect=[0.0, 0.0, 0.5, 1.0]),
            patch("openplaytest.brains.mcp_server.time.sleep") as sleep,
        ):
            self.assertEqual(self.call("wait_for", {
                "scene": "game", "panel": "inventory", "element": "equip", "poll_interval_sec": 0.5,
            }), ({"ok": True}, False))
        self.assertEqual(sleep.call_args_list, [call(0.5)] * 3)
        self.assertEqual(self.adapter.get_state.call_count, 4)

    def test_wait_for_clamps_timeout_to_thirty_seconds(self):
        self.adapter.get_state.return_value.to_dict.return_value = {"scene": "lobby"}
        with (
            patch("openplaytest.brains.mcp_server.time.monotonic", side_effect=[0.0, 0.0, 30.0]),
            patch("openplaytest.brains.mcp_server.time.sleep") as sleep,
        ):
            result, is_error = self.call("wait_for", {
                "scene": "game", "timeout_sec": 300, "poll_interval_sec": 100,
            })
        self.assertTrue(is_error)
        self.assertFalse(result["ok"])
        sleep.assert_called_once_with(30.0)

    def test_move_keys_clamps_duration_and_taps_for_zero(self):
        driver = Mock(spec=["hold_keys", "press_keys"])
        self.server.input_driver = driver
        self.assertEqual(self.call("move_keys", {"keys": ["w", "d"], "seconds": 60}), ({"ok": True}, False))
        driver.hold_keys.assert_called_once_with(["w", "d"], 10.0)
        driver.press_keys.assert_not_called()
        for seconds in (0, -1):
            with self.subTest(seconds=seconds):
                driver.reset_mock()
                self.assertEqual(self.call("move_keys", {"keys": ["w"], "seconds": seconds}), ({"ok": True}, False))
                driver.press_keys.assert_called_once_with(["w"])
                driver.hold_keys.assert_not_called()
        for keys in ([], ["w", 1], [""]):
            with self.subTest(keys=keys):
                driver.reset_mock()
                self.assertTrue(self.call("move_keys", {"keys": keys, "seconds": 1})[1])
                driver.hold_keys.assert_not_called()
                driver.press_keys.assert_not_called()

    def test_move_keys_supports_press_only_driver(self):
        driver = Mock(spec=["press_keys"])
        self.server.input_driver = driver
        self.assertEqual(self.call("move_keys", {"keys": ["w"], "seconds": 1}), ({"ok": True}, False))
        driver.press_keys.assert_called_once_with(["w"])
