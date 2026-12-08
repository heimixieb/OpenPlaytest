"""Synthetic TownSquare RPG with reproducible client and server faults."""

from __future__ import annotations

import argparse
import base64
import json
import os
import tempfile
import threading
import time
from collections import Counter, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openplaytest.adapters import L2AdapterServer
from openplaytest.core.visual_diff import encode_png_rgb
from openplaytest.types import GameStateSnapshot, LogEvent, UIElement

_CLIENT_ERROR = "AttributeError: 'NoneType' object has no attribute 'journal_entries'"
_SERVER_ERROR = "[ERROR] rpc ignored method_id=999123456"
_WALL_POSITION = (10.0, 0.0, 10.0)
_MAX_ERRORS = 500
_MAX_MEMBERS = 100
_MAX_TRADES = 200
_MAX_ROOM_BYTES = 1024 * 1024
_MAX_LOG_BYTES = 1024 * 1024
_MOVE_STEP = 0.25
_MIN_X, _MAX_X = 6.0, _WALL_POSITION[0]
_MIN_Y, _MAX_Y = -4.0, 4.0
MAP_BOUNDS = (160, 72, 740, 384)
WALL_X = 670
_PLAYER_RADIUS = 18
_FRAME_WIDTH = 320
_FRAME_HEIGHT = 180


@dataclass(frozen=True)
class DemoButton:
    id: str
    label: str
    bounds: tuple[int, int, int, int]
    action: str
    accent: str
    panel: str | None = None


BUTTONS = (
    DemoButton("btn_bag", "Bag", (20, 120, 112, 34), "toggle_bag", "#38bdf8", "Bag"),
    DemoButton(
        "btn_buggy_journal", "Journal", (20, 168, 112, 34),
        "open_buggy_panel", "#f43f5e", "BuggyJournal",
    ),
    DemoButton("btn_trade", "Trade", (20, 216, 112, 34), "send_unknown_rpc", "#f59e0b"),
    DemoButton("btn_reset", "Reset Scene", (20, 264, 112, 34), "reset_scene", "#10b981"),
)
_CLICK_ACTIONS = {button.id: button.action for button in BUTTONS}


def player_bounds(position: tuple[float, float, float]) -> tuple[int, int, int, int]:
    left, top, _, bottom = MAP_BOUNDS
    x, y, _ = position
    map_width = WALL_X - left - 2 * _PLAYER_RADIUS
    map_height = bottom - top - 2 * _PLAYER_RADIUS
    px = round(left + _PLAYER_RADIUS + (x - _MIN_X) * map_width / (_MAX_X - _MIN_X))
    py = round(top + _PLAYER_RADIUS + (y - _MIN_Y) * map_height / (_MAX_Y - _MIN_Y))
    return px - _PLAYER_RADIUS, py - _PLAYER_RADIUS, px + _PLAYER_RADIUS, py + _PLAYER_RADIUS


def scene_rectangles(
    position: tuple[float, float, float], panels: list[str], at_wall: bool
) -> Iterator[tuple[tuple[int, int, int, int], str]]:
    left, top, right, bottom = MAP_BOUNDS
    yield MAP_BOUNDS, "#1b3a2d"
    for row, y in enumerate(range(top, bottom, 48)):
        for col, x in enumerate(range(left, WALL_X, 48)):
            color = ("#204234", "#234737", "#284d3e", "#2e5947")[(row + col) % 4]
            yield (x + 1, y + 1, min(x + 48, WALL_X), min(y + 48, bottom)), color
    yield (WALL_X, top, right, bottom), "#334155"
    if "Bag" in panels:
        yield (240, 118, 560, 322), "#38bdf8"
        yield (242, 120, 558, 320), "#111622"
        for y in (174, 216, 258):
            yield (268, y, 532, y + 32), "#1a2233"
    yield player_bounds(position), "#f59e0b" if at_wall else "#38bdf8"
    if "BuggyJournal" in panels:
        yield MAP_BOUNDS, "#828282"
        yield (left, top, right, top + 2), "#f43f5e"


def _room_value(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 128


def _perceptual_hash(rgb: bytes, width: int, height: int) -> str:
    bits = 0
    for row in range(8):
        luminance = []
        for col in range(9):
            x = (2 * col + 1) * width // 18
            y = (2 * row + 1) * height // 16
            offset = (y * width + x) * 3
            red, green, blue = rgb[offset:offset + 3]
            luminance.append(299 * red + 587 * green + 114 * blue)
        for left, right in zip(luminance, luminance[1:], strict=False):
            bits = (bits << 1) | (left > right)
    return f"{bits:016x}"


def _load_room(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        data = stream.read(_MAX_ROOM_BYTES + 1)
    if len(data) > _MAX_ROOM_BYTES:
        raise ValueError("Room file is too large")
    room = json.loads(data.decode("utf-8"))
    if (
        not isinstance(room, dict)
        or not _room_value(room.get("room_id"))
        or not isinstance(room.get("host_ready"), bool)
        or not isinstance(room.get("members"), list)
        or not isinstance(room.get("trades"), list)
        or not all(map(_room_value, room["members"]))
        or not all(map(_room_value, room["trades"]))
    ):
        raise ValueError("Invalid room structure")
    room["members"] = list(dict.fromkeys(room["members"]))
    if len(room["members"]) > _MAX_MEMBERS:
        raise ValueError("Room has too many members")
    room["trades"] = room["trades"][-_MAX_TRADES:]
    return room


def _save_room(path: Path, room: dict[str, Any]) -> None:
    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.",
            suffix=".tmp", delete=False,
        ) as stream:
            pending = Path(stream.name)
            json.dump(room, stream)
        pending.replace(path)
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def prepare_demo_logs(*paths: Path) -> None:
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        path.with_name(path.name + ".1").unlink(missing_ok=True)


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
        self.errors: deque[LogEvent] = deque(maxlen=_MAX_ERRORS)
        self.dropped_error_count = 0
        self.elements = [
            UIElement(button.id, "button", button.label, button.label, bounds=button.bounds)
            for button in BUTTONS
        ] + [
            UIElement("lbl_title", "label", "TownSquare", "TownSquare", bounds=(180, 20, 280, 42)),
        ]
        self._frame_width = _FRAME_WIDTH
        self._frame_cache_key: tuple[Any, ...] | None = None
        self._frame_rgb = b""
        self._frame_metrics: dict[str, Any] = {}
        self._reset()

    def _reset(self) -> None:
        self.active_panels: list[str] = []
        self.position = (8.0, 0.0, 10.0)
        self.fps = 60.0
        self.memory_mb = 180.0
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
                    "synthetic_rgb": frame["mean_rgb"],
                    "synthetic_dominant_ratio": frame["dominant_ratio"],
                    "synthetic_phash": frame["phash"],
                    "dropped_error_count": self.dropped_error_count,
                },
            )

    def dump_ui(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"elements": self.elements if int(params.get("max_depth", 6)) > 0 else []}

    @staticmethod
    def _requested_width(params: dict[str, Any], default: int) -> int:
        return max(32, min(_FRAME_WIDTH, int(params.get("max_width", default))))

    def _render_frame(self, width: int) -> None:
        key = (width, self.position, tuple(self.active_panels), self.at_wall)
        if key == self._frame_cache_key:
            return
        height = width * _FRAME_HEIGHT // _FRAME_WIDTH
        left, top, right, bottom = MAP_BOUNDS
        pixels = bytearray(width * height * 3)
        for (x0, y0, x1, y1), color in scene_rectangles(
            self.position, self.active_panels, self.at_wall
        ):
            x0 = (x0 - left) * width // (right - left)
            x1 = (x1 - left) * width // (right - left)
            y0 = (y0 - top) * height // (bottom - top)
            y1 = (y1 - top) * height // (bottom - top)
            row = bytes.fromhex(color[1:]) * (x1 - x0)
            for y in range(y0, y1):
                offset = (y * width + x0) * 3
                pixels[offset:offset + len(row)] = row

        self._frame_cache_key = key
        self._frame_rgb = bytes(pixels)
        self._frame_metrics = {}

    def _frame_stats(self, width: int | None = None) -> dict[str, Any]:
        width = self._frame_width if width is None else width
        self._render_frame(width)
        if not self._frame_metrics:
            rgb = self._frame_rgb
            channels = (rgb[::3], rgb[1::3], rgb[2::3])
            counts = Counter(zip(*channels, strict=False))
            total = len(rgb) // 3
            height = total // width
            self._frame_metrics = {
                "width": width,
                "height": height,
                "phash": _perceptual_hash(rgb, width, height),
                "mean_rgb": tuple(sum(channel) / total for channel in channels),
                "dominant_ratio": max(counts.values()) / total,
            }
        return {"ts": time.time(), **self._frame_metrics}

    def get_frame_stats(self, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            return self._frame_stats(self._requested_width(params, self._frame_width))

    def capture_frame(self, params: dict[str, Any]) -> dict[str, Any]:
        width = self._requested_width(params, _FRAME_WIDTH)
        height = width * _FRAME_HEIGHT // _FRAME_WIDTH
        with self.lock:
            self._frame_width = width
            self._render_frame(width)
            rgb = self._frame_rgb
        return {
            "width": width,
            "height": height,
            "format": "png",
            "data_b64": base64.b64encode(encode_png_rgb(width, height, rgb)).decode("ascii"),
        }

    @staticmethod
    def _append(path: Path, line: str) -> None:
        with path.open("a+b") as stream:
            size = stream.seek(0, os.SEEK_END)
            if size >= _MAX_LOG_BYTES:
                stream.seek(size - _MAX_LOG_BYTES)
                path.with_name(path.name + ".1").write_bytes(stream.read(_MAX_LOG_BYTES))
                stream.truncate(0)
            stream.write((line + "\n").encode("utf-8"))

    def _move_keys(self, params: dict[str, Any]) -> dict[str, Any]:
        chunks = params.get("key_chunks", [params.get("keys", [])])
        if not isinstance(chunks, (list, tuple)) or len(chunks) > 600 or any(
            not isinstance(keys, (list, tuple)) or len(keys) > 64
            or any(not isinstance(key, str) for key in keys)
            for keys in chunks
        ):
            return {"ok": False, "detail": "Expected a bounded list of key slices"}
        for keys in chunks:
            pressed = {key.lower() for key in keys}
            x, y, z = self.position
            x += _MOVE_STEP * (("d" in pressed) - ("a" in pressed))
            y += _MOVE_STEP * (("s" in pressed) - ("w" in pressed))
            self.position = (max(_MIN_X, min(_MAX_X, x)), max(_MIN_Y, min(_MAX_Y, y)), z)
            self.at_wall = self.position[0] == _MAX_X
        return {"ok": True, "detail": "move_keys"}

    def invoke_action(self, params: dict[str, Any]) -> dict[str, Any]:
        action = params.get("action")
        if action == "click":
            action = _CLICK_ACTIONS.get(str(params.get("target_id", "")))
        with self.lock:
            if action in ("create_room", "join_room", "trade_item"):
                return self._room_action(action, params)
            if action == "open_buggy_panel":
                self.active_panels = ["BuggyJournal"]
                stack = 'Traceback (most recent call last):\n  File "buggy_demo.py", in open_journal'
                self._append(self.client_log, f"{stack}\n[ERROR] {_CLIENT_ERROR}")
                if len(self.errors) == _MAX_ERRORS:
                    self.dropped_error_count += 1
                self.errors.append(LogEvent(time.time(), "client", "ERROR", _CLIENT_ERROR, stack))
            elif action == "send_unknown_rpc":
                self._append(self.server_log, _SERVER_ERROR)
            elif action == "walk_into_wall":
                self.at_wall = True
                self.position = _WALL_POSITION
            elif action == "move_keys":
                return self._move_keys(params)
            elif action == "leak_memory":
                self.memory_mb = 820.0
                self.fps = 9.5
            elif action == "toggle_bag":
                self.active_panels = [] if "Bag" in self.active_panels else ["Bag"]
            elif action == "open_bag":
                self.active_panels = ["Bag"]
            elif action == "close_bag":
                if "Bag" in self.active_panels:
                    self.active_panels.remove("Bag")
            elif action == "reset_scene":
                self._reset()
            else:
                return {"ok": False, "detail": "Unknown action or click target"}
            return {"ok": True, "detail": str(action)}

    def _room_action(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        path = self.shared_room_file
        if path is None:
            return self._update_room(action, params)

        previous = self.room
        try:
            with _room_file_lock(path):
                try:
                    self.room = _load_room(path)
                except FileNotFoundError:
                    if action != "create_room":
                        return self._room_error("Room not found")
                    self.room = {}
                result = self._update_room(action, params)
                if result["ok"]:
                    _save_room(path, self.room)
                return result
        except (OSError, ValueError, RecursionError) as exc:
            self.room = previous
            return self._room_error(f"Shared room file error: {exc}")

    @staticmethod
    def _room_error(message: str) -> dict[str, Any]:
        return {"ok": False, "error": message, "detail": message}

    def _update_room(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action == "create_room":
            room_id = params.get("room_id") or "room-101"
            if not _room_value(room_id):
                return self._room_error("Invalid room ID")
            self.room = {"room_id": room_id, "host_ready": True, "members": ["host"], "trades": []}
            return {"ok": True, "detail": action, "room_id": room_id}

        room_id = self.room.get("room_id")
        requested_room = params.get("room_id", room_id if action == "trade_item" else None)
        if room_id is None or room_id != requested_room:
            return self._room_error("Room not found")
        if action == "join_room":
            members = self.room["members"]
            player = params.get("player", "guest")
            if not _room_value(player):
                return self._room_error("Invalid player")
            if player not in members:
                if len(members) >= _MAX_MEMBERS:
                    return self._room_error("Room is full")
                members.append(player)
            return {"ok": True, "detail": action, "room_id": room_id, "members": list(members)}
        trades = self.room["trades"]
        item = params.get("item", "sword")
        if not _room_value(item):
            return self._room_error("Invalid trade item")
        trades.append(item)
        del trades[:-_MAX_TRADES]
        return {"ok": True, "detail": action, "room_id": room_id, "trades": list(trades)}

    def drain_errors(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            errors = list(self.errors)
            self.errors.clear()
            return {"errors": errors, "dropped_error_count": self.dropped_error_count}

    def reload(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self.invoke_action({"action": "reset_scene"})

    def shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.done.set()
        return {"ok": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=19731)
    parser.add_argument(
        "--token", default=os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN", ""),
        help="Adapter token (prefer OPENPLAYTEST_ADAPTER_TOKEN with a fresh value per run)",
    )
    parser.add_argument("--client-log", type=Path, default=Path("runs/demo-client.log"))
    parser.add_argument("--server-log", type=Path, default=Path("runs/demo-server.log"))
    parser.add_argument("--shared-room-file", type=Path, default=None)
    args = parser.parse_args(argv)
    prepare_demo_logs(args.client_log, args.server_log)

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
            "capture_frame": game.capture_frame,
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
