"""Tests for the live UI inspector and its loopback HTTP API."""

from __future__ import annotations

import json
from http.client import HTTPConnection
from unittest import TestCase

from openplaytest.adapters.protocol import L2AdapterClient, L2AdapterServer
from openplaytest.core.inspector import (
    InspectorWebServer,
    filter_ui_elements,
    flatten_ui_elements,
    format_ui_tree,
    inspect_snapshot,
    suggest_locators,
)
from openplaytest.types import GameStateSnapshot, UIElement


def _ui_elements() -> list[UIElement]:
    return [
        UIElement(
            "hud",
            "panel",
            children=[
                UIElement("btn_bag", "button", "Inventory", "Bag", bounds=(1, 2, 30, 40)),
                UIElement("lbl_bag", "label", text="Bag hint", visible=False, enabled=False),
            ],
        ),
        UIElement("map", "panel"),
    ]


class _SnapshotAdapter:
    protocol_version = "2.0"
    server_capabilities = ("dump_ui", "invoke_action")

    def __init__(self) -> None:
        self.scene = "Town"
        self.depths: list[int] = []
        self.events: list[str] = []

    def get_state(self) -> GameStateSnapshot:
        self.events.append("get_state")
        return GameStateSnapshot(ts=1.0, scene=self.scene)

    def dump_ui(self, *, max_depth: int = 6) -> list[UIElement]:
        self.events.append("dump_ui")
        self.depths.append(max_depth)
        elements = _ui_elements()
        if self.scene == "Bag":
            elements.append(UIElement("bag_contents", "panel"))
        elif self.scene == "Map":
            elements.append(UIElement("map_contents", "panel"))
        return elements

    def invoke_action(self, action: str, params: dict) -> dict:
        self.events.append("invoke_action")
        self.scene = {"btn_bag": "Bag", "map": "Map"}[params["target_id"]]
        return {"ok": True, "action": action, "params": params}


class _LegacyAdapter:
    def get_state(self) -> GameStateSnapshot:
        return GameStateSnapshot(ts=1.0, scene="Town")

    def dump_ui(self) -> list[UIElement]:
        return _ui_elements()


class InspectorHelpersTests(TestCase):
    def test_flatten_depth_first(self) -> None:
        self.assertEqual(
            [(depth, element.id) for depth, element in flatten_ui_elements(_ui_elements())],
            [(0, "hud"), (1, "btn_bag"), (1, "lbl_bag"), (0, "map")],
        )
        self.assertEqual(flatten_ui_elements([]), [])

    def test_filter_clones_parent_chain_and_prunes_siblings(self) -> None:
        elements = _ui_elements()
        filtered = filter_ui_elements(elements, "bAg", role="BUTTON", visible_only=True)

        self.assertEqual([node.id for node in filtered], ["hud"])
        self.assertEqual([node.id for node in filtered[0].children], ["btn_bag"])
        self.assertIsNot(filtered[0], elements[0])
        self.assertIsNot(filtered[0].children[0], elements[0].children[0])
        self.assertEqual(len(elements[0].children), 2)
        self.assertEqual(filter_ui_elements(elements, "missing"), [])

    def test_filter_matches_name_text_role_and_respects_visibility(self) -> None:
        elements = _ui_elements()
        for keyword, expected in (("VENTORY", "btn_bag"), ("hint", "lbl_bag"), ("LAbEl", "lbl_bag")):
            with self.subTest(keyword=keyword):
                filtered = filter_ui_elements(elements, keyword)
                self.assertEqual([node.id for node in filtered[0].children], [expected])
        filtered = filter_ui_elements(elements, "bag", visible_only=True)
        self.assertEqual([node.id for node in filtered[0].children], ["btn_bag"])

    def test_suggest_locators_selects_and_quotes_target(self) -> None:
        button = _ui_elements()[0].children[0]
        snippets = suggest_locators(button)
        self.assertEqual(
            snippets,
            {
                "click_element": '[[brain.script_steps]]\nop = "click_element"\ntarget = "btn_bag"',
                "wait_for_element": (
                    '[[brain.script_steps]]\nop = "wait_for_element"\n'
                    'target = "btn_bag"\ntimeout_sec = 5.0'
                ),
                "assert_element_visible": (
                    '[[brain.script_steps]]\nop = "assert_element_visible"\ntarget = "btn_bag"'
                ),
            },
        )
        name = UIElement("", "button", name='Open "bag"', text="ignored")
        self.assertIn(r'target = "Open \"bag\""', suggest_locators(name)["click_element"])
        text = UIElement("", "label", text="Bag\ncontents")
        self.assertIn(r'target = "Bag\ncontents"', suggest_locators(text)["wait_for_element"])
        self.assertEqual(suggest_locators(UIElement("", "label")), {})

    def test_format_plain_and_color(self) -> None:
        elements = _ui_elements()
        plain = format_ui_tree(elements)
        self.assertEqual(
            plain.splitlines(),
            [
                "├── [panel] hud",
                '│   ├── [button] btn_bag "Bag" (1,2,30,40)',
                '│   └── [label] lbl_bag "Bag hint" hidden disabled',
                "└── [panel] map",
            ],
        )
        self.assertNotIn("\x1b", plain)
        self.assertIn("\x1b[36m[button]\x1b[0m", format_ui_tree(elements, color=True))
        self.assertNotIn("(1,2,30,40)", format_ui_tree(elements, show_bounds=False))

    def test_snapshot_without_invoke_accepts_legacy_dump(self) -> None:
        snapshot = inspect_snapshot(_LegacyAdapter(), filter_keyword="bag", visible_only=True)

        self.assertEqual(snapshot["state"]["scene"], "Town")
        self.assertEqual(snapshot["total_elements"], 4)
        self.assertEqual(snapshot["matched_elements"], 1)
        self.assertEqual(snapshot["elements"][0]["children"][1]["id"], "lbl_bag")
        self.assertEqual(snapshot["filtered_elements"][0]["children"][0]["id"], "btn_bag")
        self.assertEqual(list(snapshot["locators"]), ["btn_bag"])
        self.assertIsNone(snapshot["invoke_result"])
        self.assertEqual(snapshot["protocol_version"], "1.0")
        self.assertEqual(snapshot["capabilities"], [])

    def test_snapshot_refreshes_state_and_tree_after_invoke(self) -> None:
        adapter = _SnapshotAdapter()
        snapshot = inspect_snapshot(
            adapter, max_depth=3, invoke_action="click", invoke_params={"target_id": "btn_bag"}
        )

        self.assertEqual(
            adapter.events, ["get_state", "dump_ui", "invoke_action", "get_state", "dump_ui"]
        )
        self.assertEqual(adapter.depths, [3, 3])
        self.assertEqual(snapshot["state"]["scene"], "Bag")
        self.assertEqual(snapshot["elements"][-1]["id"], "bag_contents")
        self.assertEqual(snapshot["invoke_result"]["params"], {"target_id": "btn_bag"})
        self.assertEqual(snapshot["protocol_version"], "2.0")
        self.assertEqual(snapshot["capabilities"], ["dump_ui", "invoke_action"])


class InspectorWebServerTests(TestCase):
    def setUp(self) -> None:
        adapter = _SnapshotAdapter()

        def get_state(_params: dict) -> dict:
            return adapter.get_state().to_dict()

        def dump_ui(params: dict) -> dict:
            return {
                "elements": [
                    element.to_dict()
                    for element in adapter.dump_ui(max_depth=params.get("max_depth", 6))
                ]
            }

        def invoke_action(params: dict) -> dict:
            action = params["action"]
            return adapter.invoke_action(action, {k: v for k, v in params.items() if k != "action"})

        rpc = L2AdapterServer(
            handlers={"get_state": get_state, "dump_ui": dump_ui, "invoke_action": invoke_action}
        )
        rpc.start()
        self.addCleanup(rpc.stop)
        self.client = L2AdapterClient(port=rpc.port, timeout_sec=2)
        self.addCleanup(self.client.close)
        self.client.ping()
        self.web = self.enter_web_server()

    def enter_web_server(self) -> InspectorWebServer:
        web = InspectorWebServer(self.client, host="localhost")
        web.__enter__()
        self.addCleanup(web.__exit__, None, None, None)
        return web

    def request(
        self, method: str, path: str, body: dict | None = None, *, include_origin: bool = True
    ) -> tuple[int, dict]:
        connection = HTTPConnection("127.0.0.1", self.web.port, timeout=2)
        try:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            if method == "POST" and include_origin:
                headers["Origin"] = self.web.url
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_get_state(self) -> None:
        self.assertGreater(self.web.port, 0)
        self.assertEqual(self.web.url, f"http://127.0.0.1:{self.web.port}")
        status, data = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["state"]["scene"], "Town")
        self.assertEqual(data["protocol_version"], self.client.protocol_version)
        self.assertEqual(data["capabilities"], list(self.client.server_capabilities))

    def test_get_filtered_ui(self) -> None:
        status, data = self.request("GET", "/api/ui?filter=bag")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual((data["total"], data["matched"]), (4, 2))
        self.assertEqual([node["id"] for node in data["elements"]], ["hud"])
        status, data = self.request("GET", "/api/ui?filter=bag&role=button&visible_only=true")
        self.assertEqual(status, 200)
        self.assertEqual(data["matched"], 1)
        self.assertEqual([node["id"] for node in data["elements"][0]["children"]], ["btn_bag"])

    def test_get_locators(self) -> None:
        status, data = self.request("GET", "/api/locators?target=btn_bag")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["element"]["id"], "btn_bag")
        self.assertIn('target = "btn_bag"', data["snippets"]["click_element"])
        status, data = self.request("GET", "/api/locators?target=missing")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_invoke_accepts_both_payload_forms_and_returns_refreshed_data(self) -> None:
        for body, target, scene, contents in (
            (
                {"action": "click", "params": {"target_id": "btn_bag"}},
                "btn_bag",
                "Bag",
                "bag_contents",
            ),
            ({"op": "click", "target_id": "map"}, "map", "Map", "map_contents"),
        ):
            with self.subTest(body=body):
                status, data = self.request("POST", "/api/invoke", body)
                self.assertEqual(status, 200)
                self.assertTrue(data["ok"])
                self.assertEqual(data["result"]["action"], "click")
                self.assertEqual(data["result"]["params"], {"target_id": target})
                self.assertEqual(data["state"]["scene"], scene)
                self.assertEqual(data["elements"][-1]["id"], contents)

    def test_invoke_rejects_post_without_origin_or_token(self) -> None:
        status, data = self.request(
            "POST", "/api/invoke", {"op": "click", "target_id": "btn_bag"}, include_origin=False
        )
        self.assertEqual(status, 403)
        self.assertFalse(data["ok"])
        state_status, state = self.request("GET", "/api/state")
        self.assertEqual(state_status, 200)
        self.assertEqual(state["state"]["scene"], "Town")

    def test_rejects_non_loopback_host(self) -> None:
        with self.assertRaisesRegex(ValueError, "loopback"):
            InspectorWebServer(self.client, host="0.0.0.0")
