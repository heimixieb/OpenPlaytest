"""Drive the headless TownSquare demo with a mock or live Lumine 2 server."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import secrets
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from time import monotonic, sleep
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from openplaytest.adapters import L2AdapterClient  # noqa: E402
from openplaytest.brains.base import PatrolOrchestrator  # noqa: E402
from openplaytest.brains.lumine2 import Lumine2Brain, Lumine2Client  # noqa: E402
from openplaytest.config import PlaytestConfig, RunnerConfig  # noqa: E402
from openplaytest.core.input import DryRunInputDriver  # noqa: E402
from openplaytest.core.runner import LocalProcessRunner  # noqa: E402
from openplaytest.types import ActionChunk30Hz  # noqa: E402

DEFAULT_GOAL = "Explore TownSquare, open menus, and test movement collision"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MENU_KEYS = {"b": "open_bag", "j": "open_buggy_panel", "t": "send_unknown_rpc"}


class MockLumine2Server(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), MockLumine2Handler)
        self.frames_received = 0
        self.next_action = 0
        self.lock = Lock()

    def action(self) -> ActionChunk30Hz:
        route = (("w", "b"), ("w", "d"), ("w", "a"), ("s",), ("d", "t"))
        with self.lock:
            index = self.next_action
            self.next_action += 1
            self.frames_received += 1
        keys = list(route[index % len(route)])
        movement = [key for key in keys if key in {"w", "a", "s", "d"}]
        return ActionChunk30Hz(
            dx=12 if index % 2 == 0 else -8,
            dy=-3 if index % 2 == 0 else 2,
            wheel=0,
            key_chunks=[keys] + [movement.copy() for _ in range(5)],
        )


class MockLumine2Handler(BaseHTTPRequestHandler):
    server: MockLumine2Server

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _reply(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(200, {"ok": True, "ready": True, "model": "Lumine2", "mock": True})
        else:
            self._reply(404, {"error": "Unknown endpoint"})

    def do_POST(self) -> None:
        if self.path not in {"/reset", "/v1/chat/completions"}:
            self._reply(404, {"error": "Unknown endpoint"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4 * 1024 * 1024:
                raise ValueError("Invalid request size")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/v1/chat/completions":
                parts = payload["messages"][-1]["content"]
                image = next(
                    part["image_url"]["url"] for part in parts if part["type"] == "image_url"
                )
                if not isinstance(image, str):
                    raise ValueError("Expected an inline PNG data URL")
                prefix, _, encoded = image.partition(",")
                if prefix != "data:image/png;base64" or not base64.b64decode(
                    encoded, validate=True
                ).startswith(PNG_SIGNATURE):
                    raise ValueError("Expected an inline PNG frame")
        except (ValueError, TypeError, KeyError, IndexError, StopIteration):
            self._reply(400, {"error": "Invalid Lumine 2 request"})
            return

        if self.path == "/reset":
            with self.server.lock:
                self.server.next_action = 0
            self._reply(200, {"ok": True})
            return

        action = self.server.action()
        self._reply(200, {
            "id": "townsquare-action",
            "object": "chat.completion",
            "model": "Lumine2",
            "choices": [{
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(action.to_dict())},
            }],
        })


class LiveLumine2Client(Lumine2Client):
    """Request native Lumine 2 actions and pass JSON to the harness parser."""

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path != "/v1/chat/completions" or payload is None:
            return super()._request(path, payload)
        system, user = payload["messages"]
        goal, frame = user["content"]
        prompt = (
            "Control the player in the TownSquare game. Use WASD to move, B for Bag, "
            "J for Journal, and T for Trade. Blue is the square, dark blue is the wall, "
            "and solid gray is a broken menu. "
            f"Task: {goal['text']}"
        )
        response = super()._request(path, {
            **payload,
            "messages": [{**system, "content": prompt}, {**user, "content": [frame]}],
            "action_only": True,
        })
        message = response["choices"][0]["message"]
        content = message["content"]
        action = re.search(r"<\|action_start\|>(.*?)<\|action_end\|>", content, re.DOTALL)
        if action is None:
            if not content.lstrip().startswith(("{", "```")):
                raise ValueError("Lumine 2 response did not contain an action block")
            return response
        mouse, *chunks = action[1].split("<|action_sep|>")
        if len(chunks) != 6:
            raise ValueError("Expected six key slices in the Lumine 2 action block")
        dx, dy, wheel = map(int, mouse.split())
        message["content"] = json.dumps(ActionChunk30Hz(
            dx=dx, dy=dy, wheel=wheel, key_chunks=[keys.split() for keys in chunks]
        ).to_dict())
        return response


class TownSquareRunner(LocalProcessRunner):
    """Discover the port that buggy_demo binds when launched with --port 0."""

    def __init__(self, cfg: RunnerConfig, adapter: L2AdapterClient) -> None:
        super().__init__(cfg)
        self.adapter = adapter

    def start(self) -> dict[str, Any]:
        metadata = super().start()
        deadline = monotonic() + self.cfg.ready_timeout_sec
        log_path = Path(self.cfg.client_log_path)
        while True:
            log = log_path.read_text(encoding="utf-8", errors="replace")
            address = re.search(r"^TownSquare listening on 127\.0\.0\.1:(\d+)$", log, re.MULTILINE)
            if address:
                self.adapter.port = int(address[1])
                return metadata
            if not self.is_alive():
                raise RuntimeError("TownSquare exited before binding its adapter")
            if monotonic() >= deadline:
                raise TimeoutError("TownSquare did not publish its adapter port")
            sleep(0.02)


class TownSquareInput(DryRunInputDriver):
    """Map model keys to semantic actions on the built-in headless game."""

    def __init__(self, adapter: L2AdapterClient) -> None:
        super().__init__()
        self.adapter = adapter
        self.chunks = 0

    def _invoke(self, action: str, params: dict[str, Any] | None = None) -> None:
        reply = self.adapter.invoke_action(action, params)
        if not reply.get("ok"):
            raise RuntimeError(f"TownSquare action {action} failed: {reply.get('detail')}")

    def execute_chunk_30hz(self, chunk: ActionChunk30Hz) -> None:
        self.chunks += 1
        if self.chunks == 2:
            self._invoke("reset_scene")
            self._invoke("walk_into_wall")

        super().execute_chunk_30hz(chunk)
        keys = dict.fromkeys(key for keys in chunk.normalized_chunks() for key in keys)
        movement = [key for key in keys if key in {"w", "a", "s", "d"}]
        if movement:
            self._invoke("move_keys", {"keys": movement})
        for key in keys:
            if key in MENU_KEYS:
                self._invoke(MENU_KEYS[key])

        # Seed both log streams even if the live model never opens these menus.
        if self.chunks == 1:
            self._invoke("open_buggy_panel")
            self._invoke("send_unknown_rpc")


def run_demo(args: argparse.Namespace, base_url: str) -> int:
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    logs = Path(tempfile.mkdtemp(prefix="townsquare-logs-", dir=output))
    client_log, server_log = logs / "client.log", logs / "server.log"
    token = secrets.token_urlsafe(24)
    config = PlaytestConfig.from_dict({
        "project_name": "Lumine 2 TownSquare Demo",
        "runner": {
            "cwd": str(ROOT),
            "client_cmd": [
                sys.executable, "-B", "-m", "openplaytest.demos.buggy_demo", "--port", "0",
                "--client-log", str(client_log), "--server-log", str(server_log),
            ],
            "env": {
                "OPENPLAYTEST_ADAPTER_TOKEN": token,
                "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT))),
            },
            "ready_timeout_sec": 5.0,
            "client_log_path": str(client_log),
            "server_log_path": str(server_log),
        },
        "adapter": {"level": "L2", "port": 0, "token": token, "timeout_sec": 5.0},
        "blackbox": {
            "client_error_patterns": [r"\bAttributeError\b"],
            "relogin_deadlock_check": False,
        },
        "sentinels": {"stuck_seconds": 0.15},
        "brain": {
            "kind": "lumine2",
            "lumine2_base_url": base_url,
            "lumine2_goal": args.goal,
            "lumine2_hz": args.hz,
            "lumine2_max_steps": args.steps,
        },
        "report": {"output_dir": str(output)},
    })
    adapter = L2AdapterClient(port=0, token=token, timeout_sec=config.adapter.timeout_sec)
    if args.lumine2_url:
        client = LiveLumine2Client(base_url, timeout_sec=60.0)
    else:
        client = Lumine2Client(base_url, timeout_sec=5.0)
    result = PatrolOrchestrator(
        config,
        runner=TownSquareRunner(config.runner, adapter),
        adapter=adapter,
        brain=Lumine2Brain(client),
        input_driver=TownSquareInput(adapter),
    ).run()

    completed = next(
        (step.data.get("steps_completed", 0) for step in result.steps
         if step.name == "lumine2_explore_loop"),
        0,
    )
    print(f"Run ID: {result.run_id}")
    print(f"Steps: {completed}/{args.steps}")
    print(f"Unique findings: {len(result.findings)}")
    for kind in ("html", "markdown", "json"):
        if path := result.report_paths.get(kind):
            print(f"{Path(path).name}: {path}")
    for step in result.steps:
        if not step.ok:
            print(f"{step.name}: {step.detail}", file=sys.stderr)
    return 0 if result.ok and completed == args.steps else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lumine2-url", help="Base URL of a live GPU server")
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--hz", type=float, default=5.0)
    parser.add_argument("--out", type=Path, default=Path("runs/lumine2-demo"))
    parser.add_argument("--goal", default=DEFAULT_GOAL)
    args = parser.parse_args(argv)
    if args.steps < 1:
        parser.error("--steps must be positive")
    if args.hz <= 0 or not math.isfinite(args.hz):
        parser.error("--hz must be positive and finite")

    if args.lumine2_url:
        return run_demo(args, args.lumine2_url)
    with MockLumine2Server() as mock:
        thread = Thread(target=mock.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            return run_demo(args, f"http://127.0.0.1:{mock.server_port}")
        finally:
            mock.shutdown()
            thread.join()
            print(f"Lumine 2 frames received: {mock.frames_received}")


if __name__ == "__main__":
    raise SystemExit(main())
