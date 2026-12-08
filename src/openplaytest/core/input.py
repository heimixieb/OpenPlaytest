"""Lumine action parsing and operating-system input drivers."""

from __future__ import annotations

import ctypes
import json
import re
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from openplaytest.types import ActionChunk30Hz, InputDriver

_KEY_ALIASES = {
    "control": "ctrl",
    "esc": "escape",
    "return": "enter",
    "spacebar": "space",
}


def _key_name(key: str) -> str:
    name = key.strip().lower()
    return _KEY_ALIASES.get(name, name)


def _parse_keys(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[\s,]+", value.strip())
    if not isinstance(value, (list, tuple)):
        return []
    names = (_key_name(key) for key in value if isinstance(key, str) and key.strip())
    return list(dict.fromkeys(names))


def _integer(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def parse_lumine2_action_text(text: str) -> ActionChunk30Hz:
    action = ActionChunk30Hz(raw_text=text)
    body = text.strip()
    fence = "```"
    if body.startswith(fence) and body.endswith(fence):
        body = body.partition("\n")[2].removesuffix(fence).strip()
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        action.dx = _integer(data.get("dx"))
        action.dy = _integer(data.get("dy"))
        action.wheel = _integer(data.get("wheel"))
        chunks = data.get("key_chunks")
        if isinstance(chunks, list):
            action.key_chunks = [_parse_keys(keys) for keys in chunks[:6]]
            action.key_chunks = action.normalized_chunks()
        return action

    mouse = re.search(
        r"<mouse>\s*([+-]?\d+)[\s,]+([+-]?\d+)[\s,]+([+-]?\d+)\s*</mouse>",
        body,
        re.IGNORECASE,
    )
    if mouse:
        action.dx, action.dy, action.wheel = map(_integer, mouse.groups())
    else:
        offsets = dict(re.findall(r"\b(dx|dy|wheel)\s*=\s*([+-]?\d+)", body.lower()))
        action.dx = _integer(offsets.get("dx"))
        action.dy = _integer(offsets.get("dy"))
        action.wheel = _integer(offsets.get("wheel"))
    keys_tag = re.search(r"<keys>(.*?)</keys>", body, re.IGNORECASE | re.DOTALL)
    if keys_tag:
        action.key_chunks = [_parse_keys(keys) for keys in keys_tag[1].split("|")[:6]]
        action.key_chunks = action.normalized_chunks()
    else:
        chunk_lines = r"^[ \t]*chunk[ \t]*([0-5])[ \t]*:(.*)$"
        for index, keys in re.findall(chunk_lines, body, re.IGNORECASE | re.MULTILINE):
            action.key_chunks[int(index)] = _parse_keys(keys)
    return action


class _InputDriver:
    def __init__(self, sleep_fn: Callable[[float], Any] | None = None) -> None:
        self._sleep = time.sleep if sleep_fn is None else sleep_fn

    def _emit(self, event_type: str, **data: Any) -> None:
        raise NotImplementedError

    def click(self, x: int, y: int, button: str = "left") -> None:
        self._emit("click", x=x, y=y, button=button.lower())

    def move_mouse(self, dx: int, dy: int) -> None:
        self._emit("move_mouse", dx=dx, dy=dy)

    def key_tap(self, key: str, hold_ms: int = 50) -> None:
        key = _key_name(key)
        self._emit("key_down", key=key)
        try:
            self._sleep(hold_ms / 1000)
        finally:
            self._emit("key_up", key=key)

    def execute_chunk_30hz(self, chunk: ActionChunk30Hz) -> None:
        if chunk.dx or chunk.dy:
            self.move_mouse(chunk.dx, chunk.dy)
        if chunk.wheel:
            self._emit("wheel", delta=chunk.wheel)
        held: dict[str, None] = {}
        try:
            for key_chunk in chunk.normalized_chunks():
                keys = dict.fromkeys(_parse_keys(key_chunk))
                for key in tuple(held):
                    if key not in keys:
                        self._emit("key_up", key=key)
                        del held[key]
                for key in keys:
                    if key not in held:
                        self._emit("key_down", key=key)
                        held[key] = None
                self._sleep(1 / 30)
        finally:
            for key in reversed(held):
                self._emit("key_up", key=key)


class DryRunInputDriver(_InputDriver):
    def __init__(self, sleep_fn: Callable[[float], Any] | None = None) -> None:
        super().__init__(sleep_fn)
        self.history: list[dict[str, Any]] = []

    def _emit(self, event_type: str, **data: Any) -> None:
        self.history.append({"type": event_type, **data})


_WIN32_KEYS = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    **{f"f{index}": 0x6F + index for index in range(1, 25)},
}
_WIN32_EXTENDED = {
    "pageup", "pagedown", "end", "home", "left", "up", "right", "down", "insert", "delete"
}
_WIN32_BUTTONS = {"left": (0x02, 0x04), "right": (0x08, 0x10), "middle": (0x20, 0x40)}


@lru_cache(maxsize=1)
def _win32_api() -> Any:
    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        raise RuntimeError("Win32 input requires Windows")
    user32 = loader("user32", use_last_error=True)
    user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user32.SetCursorPos.restype = ctypes.c_int
    user32.mouse_event.argtypes = (ctypes.c_uint32,) * 4 + (ctypes.c_size_t,)
    user32.mouse_event.restype = None
    user32.keybd_event.argtypes = (
        ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_size_t
    )
    user32.keybd_event.restype = None
    user32.VkKeyScanW.argtypes = (ctypes.c_wchar,)
    user32.VkKeyScanW.restype = ctypes.c_short
    return user32


class Win32InputDriver(_InputDriver):
    def _emit(self, event_type: str, **data: Any) -> None:
        user32 = _win32_api()
        if event_type == "move_mouse":
            user32.mouse_event(0x01, data["dx"], data["dy"], 0, 0)
        elif event_type == "wheel":
            user32.mouse_event(0x0800, 0, 0, data["delta"] * 120, 0)
        elif event_type == "click":
            down, up = _WIN32_BUTTONS[data["button"]]
            if not user32.SetCursorPos(data["x"], data["y"]):
                raise OSError("SetCursorPos failed")
            user32.mouse_event(down, 0, 0, 0, 0)
            user32.mouse_event(up, 0, 0, 0, 0)
        else:
            key = data["key"]
            code = _WIN32_KEYS.get(key)
            if code is None and len(key) == 1:
                mapped = user32.VkKeyScanW(key)
                if mapped != -1:
                    code = mapped & 0xFF
            if code is None:
                raise ValueError(f"Unknown Win32 key: {key}")
            flags = (0x02 if event_type == "key_up" else 0) | (key in _WIN32_EXTENDED)
            user32.keybd_event(code, 0, flags, 0)


_X11_KEYS = {
    "alt": "Alt_L",
    "backspace": "BackSpace",
    "ctrl": "Control_L",
    "enter": "Return",
    "escape": "Escape",
    "pagedown": "Page_Down",
    "pageup": "Page_Up",
    "shift": "Shift_L",
    "space": "space",
    "tab": "Tab",
}
_X11_BUTTONS = {"left": 1, "middle": 2, "right": 3}


@lru_cache(maxsize=1)
def _x11_api() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xtst = ctypes.CDLL("libXtst.so.6")
    except OSError as exc:
        raise RuntimeError("X11 input requires Xlib and XTest") from exc
    pointer, integer = ctypes.c_void_p, ctypes.c_int
    unsigned, delay = ctypes.c_uint, ctypes.c_ulong
    signatures = (
        (x11.XOpenDisplay, (ctypes.c_char_p,), pointer),
        (x11.XCloseDisplay, (pointer,), integer),
        (x11.XStringToKeysym, (ctypes.c_char_p,), ctypes.c_ulong),
        (x11.XKeysymToKeycode, (pointer, ctypes.c_ulong), ctypes.c_ubyte),
        (xtst.XTestFakeRelativeMotionEvent, (pointer, integer, integer, delay), integer),
        (xtst.XTestFakeMotionEvent, (pointer, integer, integer, integer, delay), integer),
        (xtst.XTestFakeButtonEvent, (pointer, unsigned, integer, delay), integer),
        (xtst.XTestFakeKeyEvent, (pointer, unsigned, integer, delay), integer),
    )
    for function, argtypes, restype in signatures:
        function.argtypes = argtypes
        function.restype = restype
    return x11, xtst


class X11InputDriver(_InputDriver):
    def __init__(
        self, display: str = ":99", sleep_fn: Callable[[float], Any] | None = None
    ) -> None:
        super().__init__(sleep_fn)
        self.display = display

    def _emit(self, event_type: str, **data: Any) -> None:
        x11, xtst = _x11_api()
        display = x11.XOpenDisplay(self.display.encode())
        if not display:
            raise RuntimeError(f"Cannot open X11 display {self.display}")
        try:
            if event_type == "move_mouse":
                ok = xtst.XTestFakeRelativeMotionEvent(display, data["dx"], data["dy"], 0)
            elif event_type == "wheel":
                delta = data["delta"]
                button = 4 if delta > 0 else 5
                ok = True
                for _ in range(abs(delta)):
                    pressed = xtst.XTestFakeButtonEvent(display, button, True, 0)
                    released = xtst.XTestFakeButtonEvent(display, button, False, 0)
                    ok = bool(ok and pressed and released)
            elif event_type == "click":
                button = _X11_BUTTONS[data["button"]]
                moved = xtst.XTestFakeMotionEvent(display, -1, data["x"], data["y"], 0)
                pressed = xtst.XTestFakeButtonEvent(display, button, True, 0)
                released = xtst.XTestFakeButtonEvent(display, button, False, 0)
                ok = moved and pressed and released
            else:
                key = data["key"]
                keysym_name = _X11_KEYS.get(key, key if len(key) == 1 else key.title())
                keysym = x11.XStringToKeysym(keysym_name.encode())
                if not keysym and len(key) == 1:
                    keysym = x11.XStringToKeysym(f"U{ord(key):04X}".encode())
                keycode = x11.XKeysymToKeycode(display, keysym) if keysym else 0
                if not keycode:
                    raise ValueError(f"Unknown X11 key: {key}")
                ok = xtst.XTestFakeKeyEvent(display, keycode, event_type == "key_down", 0)
            if not ok:
                raise RuntimeError(f"XTest rejected input event {event_type}")
        finally:
            x11.XCloseDisplay(display)


def build_input_driver(
    backend: str = "dry_run", display: str = ":99", sleep_fn: Any = None
) -> InputDriver:
    name = backend.lower()
    if name == "dry_run":
        return DryRunInputDriver(sleep_fn)
    if name in {"win32", "windows_vdd"}:
        return Win32InputDriver(sleep_fn)
    if name in {"x11", "linux_xvfb_wine", "xdotool"}:
        return X11InputDriver(display, sleep_fn)
    raise ValueError(f"Unknown input backend: {backend}")
