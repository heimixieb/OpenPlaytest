"""Tests for the bundled tkinter 2D visual demo and `openplaytest demo --visual`."""

from __future__ import annotations

import threading
import time
from pathlib import Path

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
        assert "open_bag" in game.last_event
        assert game.event_count == 1
        client.shutdown()
    finally:
        server.stop()


def test_visual_demo_headless_cli_starts_and_shuts_down(tmp_path: Path) -> None:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    thread = threading.Thread(
        target=visual_demo.main,
        args=(
            [
                "--port",
                str(port),
                "--client-log",
                str(tmp_path / "c.log"),
                "--server-log",
                str(tmp_path / "s.log"),
                "--headless",
            ],
        ),
        daemon=True,
    )
    thread.start()
    client = L2AdapterClient("127.0.0.1", port)
    assert client.connect(timeout_sec=5.0)
    state = client.get_state()
    assert state.scene == "TownSquare"
    client.shutdown()
    thread.join(timeout=3.0)
    assert not thread.is_alive()
    time.sleep(0.01)
