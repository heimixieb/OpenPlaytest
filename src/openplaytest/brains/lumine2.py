"""Lumine 2 HTTP bridge and frame-driven patrol brain."""

from __future__ import annotations

import base64
import json
from time import monotonic, sleep
from typing import Any
from urllib.request import Request, urlopen

from openplaytest.brains.base import PatrolContext, begin_step, finish_step
from openplaytest.core.input import parse_lumine2_action_text
from openplaytest.core.path_safety import validate_remote_url
from openplaytest.types import ActionChunk30Hz, RunStatus, StepResult


class Lumine2Client:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        model: str = "Lumine2",
        timeout_sec: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        validate_remote_url(self.base_url)
        self.model = model
        self.timeout_sec = timeout_sec

    def health(self) -> dict[str, Any]:
        return self._request("/health")

    def reset(self) -> dict[str, Any]:
        return self._request("/reset", {})

    def predict_action(
        self, frame_bytes: bytes, goal: str, image_format: str = "png"
    ) -> ActionChunk30Hz:
        mime_subtype = image_format.lower().lstrip(".")
        if len(frame_bytes) > 8 * 1024 * 1024:
            raise ValueError("Lumine 2 frame payload exceeds 8 MiB")
        if mime_subtype == "jpg":
            mime_subtype = "jpeg"
        encoded = base64.b64encode(frame_bytes).decode("ascii")
        response = self._request(
            "/v1/chat/completions",
            {
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Play the game using the current frame and goal. Return a 200ms "
                            "action as JSON with dx, dy, wheel, and six key_chunks arrays."
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": goal},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/{mime_subtype};base64,{encoded}"
                                },
                            },
                        ],
                    },
                ],
            },
        )
        return parse_lumine2_action_text(response["choices"][0]["message"]["content"])

    def _request(
        self, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        request = Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        with urlopen(request, timeout=self.timeout_sec) as response:
            body = response.read(2 * 1024 * 1024 + 1)
        if len(body) > 2 * 1024 * 1024:
            raise ValueError("Lumine 2 response exceeds 2 MiB")
        result = json.loads(body) if body else {}
        if not isinstance(result, dict):
            raise ValueError("Lumine 2 returned a non-object JSON response")
        return result


class Lumine2Brain:
    name = "lumine2"

    def __init__(self, client: Lumine2Client | None = None) -> None:
        self.client = client

    def run(self, context: PatrolContext) -> list[StepResult]:
        if context.cancel_event is not None and context.cancel_event.is_set():
            context.run_status = RunStatus.ABORTED.value
            return [StepResult("lumine2_cancelled", True, 0.0, data={"stopped": "cancelled"}, soft_failed=True)]
        config = context.config.brain
        client = self.client
        if client is None:
            client = Lumine2Client(config.lumine2_base_url, config.lumine2_model)
        started = monotonic()
        health_data: dict[str, Any] = {"dry_run": config.lumine2_dry_run}
        health_error = ""
        if not config.lumine2_dry_run:
            try:
                health = client.health()
                health_data["health"] = health
                if health.get("ok") is False or health.get("ready") is False:
                    raise RuntimeError("Lumine 2 server is not ready")
                reset = client.reset()
                health_data["reset"] = reset
                if reset.get("ok") is False:
                    raise RuntimeError("Lumine 2 memory reset failed")
            except Exception as exc:
                health_error = str(exc) or type(exc).__name__
        health_step = StepResult(
            "lumine2_health", not health_error, monotonic() - started, health_error, data=health_data
        )
        finish_step(context, health_step)
        begin_step(context, "lumine2_explore_loop")
        exploration = self._explore(context, client, health_step.ok)
        finish_step(context, exploration)
        return [health_step, exploration]

    def _explore(
        self, context: PatrolContext, client: Lumine2Client, ready: bool
    ) -> StepResult:
        if not ready:
            return StepResult("lumine2_explore_loop", False, 0.0, "Lumine 2 is unavailable")

        config = context.config.brain
        started = monotonic()
        completed = 0
        detail = ""
        try:
            if config.lumine2_hz <= 0:
                raise ValueError("lumine2_hz must be positive")
            interval = 1.0 / config.lumine2_hz
            frame = None
            for index in range(config.lumine2_max_steps):
                if context.cancel_event is not None and context.cancel_event.is_set():
                    context.run_status = RunStatus.ABORTED.value
                    break
                tick_started = monotonic()
                if frame is None:
                    state = context.adapter.get_state()
                    frame, _ = context.capture_and_check(state=state)
                if context.cancel_event is not None and context.cancel_event.is_set():
                    context.run_status = RunStatus.ABORTED.value
                    break
                if config.lumine2_dry_run:
                    chunk = ActionChunk30Hz()
                else:
                    if frame is None or not frame.image_bytes:
                        raise RuntimeError("No frame available for Lumine 2 prediction")
                    chunk = client.predict_action(
                        frame.image_bytes, config.lumine2_goal, frame.image_format
                    )
                if context.cancel_event is not None and context.cancel_event.is_set():
                    context.run_status = RunStatus.ABORTED.value
                    break
                context.recorder.record_action("lumine2_chunk", chunk.to_dict())
                context.input_driver.execute_chunk_30hz(chunk)
                completed += 1
                if index + 1 < config.lumine2_max_steps:
                    delay = max(0.0, interval - (monotonic() - tick_started))
                    if context.cancel_event is not None:
                        if context.cancel_event.wait(delay):
                            context.run_status = RunStatus.ABORTED.value
                            break
                    elif delay:
                        sleep(delay)
                active_input = bool(chunk.dx or chunk.dy or chunk.wheel or any(chunk.key_chunks))
                frame, _ = context.capture_and_check(
                    active_input=active_input, state=context.adapter.get_state()
                )
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
        return StepResult(
            "lumine2_explore_loop",
            not detail,
            monotonic() - started,
            detail,
            data={"steps_completed": completed, "dry_run": config.lumine2_dry_run},
        )
