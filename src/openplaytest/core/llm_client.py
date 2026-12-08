"""Shared client for OpenAI-compatible chat completion endpoints."""

from __future__ import annotations

import base64
import errno
import http.client
import json
import os
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice
from threading import Lock
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from openplaytest.core.path_safety import validate_remote_url


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urlopen(request: Request, *, timeout: float) -> Any:
    return build_opener(_NoRedirect()).open(request, timeout=timeout)


@dataclass
class LLMClientConfig:
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    api_key_env: str = ""
    timeout_sec: float = 30.0
    max_retries: int = 1
    retry_backoff_sec: float = 0.5
    max_calls: int = 0
    temperature: float | None = None
    max_tokens: int | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)
    allow_insecure_http: bool | None = None
    max_response_bytes: int = 2 * 1024 * 1024


class LLMClientError(RuntimeError):
    """A chat completion request failed or returned an invalid response."""


class LLMConnectionError(LLMClientError):
    """The chat completion endpoint refused the connection or is unreachable."""


class LLMAuthError(LLMClientError):
    """The chat completion endpoint rejected authentication or access."""


class LLMBudgetExceededError(LLMClientError):
    """The client has used its configured number of HTTP attempts."""


class LLMUnavailableError(LLMClientError):
    """The endpoint is temporarily unavailable."""


@dataclass
class _EndpointState:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0


_FAILURE_LIMIT = 3
_COOLDOWN_SECONDS = 30.0


_UNREACHABLE_ERRNOS = {errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN}
_UNREACHABLE_WINERRORS = {10050, 10051, 10061, 10065}


def classify_endpoint_error(exc: BaseException) -> LLMConnectionError | LLMAuthError | LLMUnavailableError | None:
    if isinstance(exc, (LLMConnectionError, LLMAuthError, LLMUnavailableError)):
        return exc
    if isinstance(exc, HTTPError):
        if exc.code in (401, 403):
            return LLMAuthError(f"Chat completion failed: HTTP {exc.code} {exc.reason}")
        return None

    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror)) or (
        isinstance(reason, OSError)
        and (
            reason.errno in _UNREACHABLE_ERRNOS
            or reason.errno in _UNREACHABLE_WINERRORS
            or getattr(reason, "winerror", None) in _UNREACHABLE_WINERRORS
        )
    ):
        return LLMConnectionError(f"Chat completion endpoint is unreachable: {reason}")
    return None


@dataclass
class LLMResponse:
    content: str
    raw: dict[str, Any]
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    elapsed_sec: float = 0.0


def extract_json_object(text: str) -> dict[str, Any]:
    """Decode a JSON object from plain, fenced, or prose-wrapped text."""
    text = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.IGNORECASE | re.DOTALL)
    if fence:
        text = fence[1]
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        decoder = json.JSONDecoder()
        # Try outer opening braces first. The decoder handles nesting and quoted braces.
        for match in islice(re.finditer(r"\{", text), 16):
            try:
                value, _ = decoder.raw_decode(text, match.start())
            except (ValueError, RecursionError):
                continue
            return value
    else:
        if isinstance(value, dict):
            return value
    raise ValueError("No valid JSON object found")


def encode_image_data_url(image_bytes: bytes, image_format: str = "png") -> str:
    fmt = image_format.strip().lower()
    if fmt == "jpg":
        fmt = "jpeg"
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:image/{fmt};base64,{encoded}"


class OpenAICompatibleClient:
    def __init__(
        self,
        cfg: LLMClientConfig,
        *,
        transport: Callable[..., Any] | None = None,
    ) -> None:
        self.cfg = cfg
        self.calls_used = 0
        self._budget_lock = Lock()
        self._endpoint_states: dict[str, _EndpointState] = {}
        self._transport = transport

    @property
    def calls_remaining(self) -> int | None:
        if self.cfg.max_calls <= 0:
            return None
        return max(0, self.cfg.max_calls - self.calls_used)

    def resolve_api_key(self) -> str:
        return self.cfg.api_key or (
            os.environ.get(self.cfg.api_key_env, "") if self.cfg.api_key_env else ""
        )

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {"model": self.cfg.model, "messages": messages}
        temperature = self.cfg.temperature if temperature is None else temperature
        max_tokens = self.cfg.max_tokens if max_tokens is None else max_tokens
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        api_key = self.resolve_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.cfg.extra_headers)
        base_url = validate_remote_url(
            self.cfg.base_url, allow_insecure_http=self.cfg.allow_insecure_http
        )
        endpoint = urlsplit(base_url)
        if endpoint.query or endpoint.fragment:
            raise ValueError("Chat completion base URL cannot include a query or fragment")
        _ = endpoint.port  # Validate port syntax before constructing the request.
        url = f"{base_url.rstrip('/')}/chat/completions"
        limit = self.cfg.max_response_bytes
        if limit <= 0:
            raise ValueError("max_response_bytes must be positive")
        transport = urlopen if self._transport is None else self._transport
        started = time.monotonic()
        retries = 0

        with self._budget_lock:
            if self.calls_remaining == 0:
                raise LLMBudgetExceededError("Chat completion call budget exhausted")
            state = self._endpoint_states.setdefault(url, _EndpointState())
            if state.cooldown_until > time.monotonic():
                raise LLMUnavailableError("Chat completion endpoint is in cooldown")

        while True:
            with self._budget_lock:
                if self.calls_remaining == 0:
                    raise LLMBudgetExceededError("Chat completion call budget exhausted")
                self.calls_used += 1

            failure: BaseException | None = None
            try:
                request = Request(
                    url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
                )
                with transport(request, timeout=self.cfg.timeout_sec) as response:
                    body = response.read(limit + 1)
                    if len(body) > limit:
                        raise LLMClientError("Chat completion response exceeds byte limit")
                    raw = json.loads(body)
            except HTTPError as exc:
                exc.close()
                if endpoint_error := classify_endpoint_error(exc):
                    raise endpoint_error from exc
                if exc.code == 400 and "response_format" in payload:
                    del payload["response_format"]
                    continue
                if exc.code != 429 and not 500 <= exc.code <= 599:
                    raise LLMClientError(f"Chat completion failed: {exc}") from exc
                failure = exc
            except (OSError, http.client.HTTPException) as exc:
                if endpoint_error := classify_endpoint_error(exc):
                    raise endpoint_error from exc
                failure = exc
            except (ValueError, TypeError, RecursionError) as exc:
                raise LLMClientError(f"Invalid chat completion request or response: {exc}") from exc
            else:
                break
            finally:
                # A response or a permanent error ends a streak of transient failures.
                if failure is None:
                    with self._budget_lock:
                        state.consecutive_failures = 0
                        state.cooldown_until = 0.0

            if retries >= self.cfg.max_retries:
                with self._budget_lock:
                    state.consecutive_failures += 1
                    if state.consecutive_failures >= _FAILURE_LIMIT:
                        state.cooldown_until = time.monotonic() + _COOLDOWN_SECONDS
                raise LLMClientError(f"Chat completion failed: {failure}") from failure
            if self.calls_remaining == 0:
                raise LLMBudgetExceededError("Chat completion call budget exhausted") from failure
            time.sleep(self.cfg.retry_backoff_sec * (2 ** retries))
            retries += 1

        try:
            content = raw["choices"][0]["message"]["content"]
        except (IndexError, KeyError, TypeError) as exc:
            raise LLMClientError("Chat completion response is missing message content") from exc
        if isinstance(content, list):
            content = "".join(
                part["text"]
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
            )
        if not isinstance(content, str):
            raise LLMClientError("Chat completion response has invalid message content")
        model = raw.get("model")
        usage = raw.get("usage")
        return LLMResponse(
            content=content,
            raw=raw,
            model=model if isinstance(model, str) else "",
            usage=usage if isinstance(usage, dict) else {},
            elapsed_sec=time.monotonic() - started,
        )

    def chat_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        images: list[tuple[bytes, str]] | None = None,
        json_mode: bool = False,
    ) -> tuple[dict[str, Any], LLMResponse]:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        content: str | list[dict[str, Any]] = prompt
        if images:
            content = [{"type": "text", "text": prompt}]
            content.extend(
                {
                    "type": "image_url",
                    "image_url": {"url": encode_image_data_url(image_bytes, image_format)},
                }
                for image_bytes, image_format in images
            )
        messages.append({"role": "user", "content": content})
        response = self.chat_completion(messages, json_mode=json_mode)
        return extract_json_object(response.content), response
