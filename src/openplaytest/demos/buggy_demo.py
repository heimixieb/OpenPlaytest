"""Synthetic TownSquare RPG with reproducible client and server faults."""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from openplaytest.adapters import L2AdapterServer
from openplaytest.types import GameStateSnapshot, LogEvent, UIElement

_CLIENT_ERROR = "AttributeError: 'NoneType' object has no attribute 'journal_entries'"
_SERVER_ERROR = "[ERROR] rpc ignored method_id=999123456"
_WALL_POSITION = (10.0, 0.0, 10.0)
_CLICK_ACTIONS = {
    "btn_bag": "open_bag",
    "btn_buggy_journal": "open_buggy_panel",
    "btn_trade": "send_unknown_rpc",
}


@contextmanager
def _room_file_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


class TownSquare:
    def __init__(
        self, client_log: Path, server_log: Path, shared_room_file: Path | None = None
    ) -> None:
        self.client_log = client_log
        self.server_log = server_log
        self.shared_room_file = shared_room_file
        self.room: dict[str, Any] = {}
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.errors: list[LogEvent] = []
        self.elements = [
            UIElement("btn_bag", "button", "Bag", "Bag", bounds=(20, 120, 112, 34)),
            UIElement(
                "btn_buggy_journal", "button", "Journal", "Journal", bounds=(20, 168, 112, 34)
            ),
            UIElement("btn_trade", "button", "Trade", "Trade", bounds=(20, 216, 112, 34)),
            UIElement("lbl_title", "label", "TownSquare", "TownSquare", bounds=(180, 20, 280, 42)),
        ]
        self._reset()

    def _reset(self) -> None:
        self.active_panels: list[str] = []
        self.position = (8.0, 0.0, 10.0)
        self.fps = 60.0
        self.memory_mb = 180.0
        self.synthetic_rgb = (75, 115, 155)
        self.at_wall = False

    def get_state(self, _params: dict[str, Any]) -> GameStateSnapshot:
        with self.lock:
            frame = self._frame_stats()
            return GameStateSnapshot(
                ts=time.time(),
                scene="TownSquare",
                position=self.position,
                fps=self.fps,
                memory_mb=self.memory_mb,
                active_panels=list(self.active_panels),
                ui_tree=self.elements,
                extra={
                    "synthetic_rgb": self.synthetic_rgb,
                    "synthetic_dominant_ratio": frame["dominant_ratio"],
                    "synthetic_phash": frame["phash"],
                },
            )

    def dump_ui(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"elements": self.elements if int(params.get("max_depth", 6)) > 0 else []}

    def _frame_stats(self) -> dict[str, Any]:
        blank = self.synthetic_rgb == (130, 130, 130)
        if blank:
            phash = "0000000000000000"
        else:
            phash = "4aca2273aa5a19cd" if int(self.position[0]) % 2 else "5aca2273aa5a19cd"
        return {
            "ts": time.time(),
            "width": 640,
            "height": 360,
            "phash": phash,
            "mean_rgb": self.synthetic_rgb,
            "dominant_ratio": 1.0 if blank else 0.24,
        }

    def get_frame_stats(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            return self._frame_stats()

    @staticmethod
    def _append(path: Path, line: str) -> None:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    def invoke_action(self, params: dict[str, Any]) -> dict[str, Any]:
        action = params.get("action")
        if action == "click":
            action = _CLICK_ACTIONS.get(str(params.get("target_id", "")))
        with self.lock:
            if action in ("create_room", "join_room", "trade_item"):
                return self._room_action(action, params)
            if action == "open_buggy_panel":
                self.active_panels = ["BuggyJournal"]
                self.synthetic_rgb = (130, 130, 130)
                stack = 'Traceback (most recent call last):\n  File "buggy_demo.py", in open_journal'
                self._append(self.client_log, f"{stack}\n[ERROR] {_CLIENT_ERROR}")
                self.errors.append(LogEvent(time.time(), "client", "ERROR", _CLIENT_ERROR, stack))
            elif action == "send_unknown_rpc":
                self._append(self.server_log, _SERVER_ERROR)
            elif action == "walk_into_wall":
                self.at_wall = True
                self.position = _WALL_POSITION
                self.synthetic_rgb = (40, 80, 120)
            elif action == "move_keys":
                if not self.at_wall:
                    x, y, z = self.position
                    self.position = (x + 1.0, y, z)
            elif action == "leak_memory":
                self.memory_mb = 820.0
                self.fps = 9.5
            elif action == "open_bag":
                self.active_panels = ["Bag"]
                self.synthetic_rgb = (75, 115, 155)
            elif action == "reset_scene":
                self._reset()
            else:
                return {"ok": False, "detail": "Unknown action or click target"}
            return {"ok": True, "detail": str(action)}

    def _room_action(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        path = self.shared_room_file
        if path is None:
            return self._update_room(action, params)

        with _room_file_lock(path):
            if action != "create_room":
                self.room = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            result = self._update_room(action, params)
            if result["ok"]:
                pending = path.with_suffix(path.suffix + ".tmp")
                pending.write_text(json.dumps(self.room), encoding="utf-8")
                pending.replace(path)
            return result

    def _update_room(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action == "create_room":
            room_id = params.get("room_id") or "room-101"
            self.room = {"room_id": room_id, "host_ready": True, "members": ["host"], "trades": []}
            return {"ok": True, "detail": action, "room_id": room_id}

        room_id = self.room.get("room_id")
        requested_room = params.get("room_id", room_id if action == "trade_item" else None)
        if room_id is None or room_id != requested_room:
            return {"ok": False, "detail": "Room not found"}
        if action == "join_room":
            members = self.room["members"]
            members.append(params.get("player", "guest"))
            return {"ok": True, "detail": action, "room_id": room_id, "members": list(members)}
        trades = self.room["trades"]
        trades.append(params.get("item", "sword"))
        return {"ok": True, "detail": action, "room_id": room_id, "trades": list(trades)}

    def drain_errors(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            errors, self.errors = self.errors, []
            return {"errors": errors}

    def reload(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self.invoke_action({"action": "reset_scene"})

    def shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.done.set()
        return {"ok": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=19731)
    parser.add_argument("--token", default=os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN", ""))
    parser.add_argument("--client-log", type=Path, default=Path("runs/demo-client.log"))
    parser.add_argument("--server-log", type=Path, default=Path("runs/demo-server.log"))
    parser.add_argument("--shared-room-file", type=Path, default=None)
    args = parser.parse_args(argv)
    for log in (args.client_log, args.server_log):
        log.parent.mkdir(parents=True, exist_ok=True)
        log.touch()

    game = TownSquare(args.client_log, args.server_log, shared_room_file=args.shared_room_file)
    server = L2AdapterServer(
        port=args.port,
        token=args.token,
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
        print(f"TownSquare listening on 127.0.0.1:{server.port}", flush=True)
        game.done.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
