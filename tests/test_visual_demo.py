"""Tests for the bundled tkinter 2D visual demo and `openplaytest demo --visual`."""

from __future__ import annotations

import threading
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

from openplaytest.adapters import L2AdapterClient, L2AdapterServer
from openplaytest.demos import visual_demo


def test_visual_town_square_records_events_and_rpc11(tmp_path: Path) -> None:
    client_log = tmp_path / "client.log"
    server_log = tmp_path / "server.log"
    client_log.touch()
    server_log.touch()
    game = visual_demo.VisualTownSquare(client_log, server_log)
    server = L2AdapterServer(
        port=0,
        engine="tkinter-visual-demo",
        handlers={
            "get_state": game.get_state,
            "dump_ui": game.dump_ui,
            "invoke_action": game.invoke_action,
            "drain_errors": game.drain_errors,
            "get_frame_stats": game.get_frame_stats,
            "reload_or_relogin": game.reload,
            "shutdown": game.shutdown,
        },
    )
    server.start()
    try:
        client = L2AdapterClient("127.0.0.1", server.port)
        assert client.connect(timeout_sec=3.0)
        assert client.protocol_version == "1.1"
        assert client.supports("invoke_action")
        res = client.invoke_action("open_bag")
        assert res["ok"] is True
        assert game.last_event == "#1 open_bag -> OK"
        assert game.event_count == 1
        assert "Bag" in client.get_state().active_panels

        assert client.invoke_action("open_buggy_panel")["ok"] is True
        assert client_log.read_text(encoding="utf-8").splitlines()[-1] == (
            "[ERROR] AttributeError: 'NoneType' object has no attribute 'journal_entries'"
        )
    finally:
        server.stop()


def test_open_bag_event_is_written_to_client_log(tmp_path: Path) -> None:
    client_log = tmp_path / "client.log"
    client_log.touch()
    game = visual_demo.VisualTownSquare(client_log, tmp_path / "server.log")
    assert game.invoke_action({"action": "open_bag"})["ok"] is True
    assert "#1 open_bag -> OK" in client_log.read_text(encoding="utf-8")


def test_visual_demo_headless_cli_starts_and_shuts_down(tmp_path: Path) -> None:
    ready = threading.Event()
    bound_server: ObservedServer | None = None
    result: Future[int] = Future()

    class ObservedServer(L2AdapterServer):
        def __init__(self, **kwargs) -> None:
            super().__init__(**kwargs)
            self.shutdown_game = kwargs["handlers"]["shutdown"]

        def start(self) -> None:
            nonlocal bound_server
            super().start()
            bound_server = self
            ready.set()

    def run() -> None:
        try:
            result.set_result(visual_demo.main([
                "--port", "0",
                "--token", "",
                "--client-log", str(tmp_path / "c.log"),
                "--server-log", str(tmp_path / "s.log"),
                "--headless",
            ]))
        except BaseException as exc:
            result.set_exception(exc)
            ready.set()

    client = None
    with patch.object(visual_demo, "L2AdapterServer", ObservedServer):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            assert ready.wait(timeout=5.0), "Visual demo did not bind its RPC server"
            if result.done():
                result.result()
            assert bound_server is not None
            client = L2AdapterClient("127.0.0.1", bound_server.port, timeout_sec=2.0)
            assert client.connect(timeout_sec=2.0)
            assert client.get_state().scene == "TownSquare"
        finally:
            try:
                if bound_server is not None:
                    try:
                        shutdown_client = client or L2AdapterClient(
                            "127.0.0.1", bound_server.port, timeout_sec=2.0
                        )
                        shutdown_client.shutdown()
                    except (OSError, RuntimeError):
                        # Wake the headless loop even if the RPC path failed.
                        bound_server.shutdown_game({})
            finally:
                thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert result.result(timeout=0) == 0
