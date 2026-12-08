"""Request guards for the loopback-only HTTP consoles."""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
from collections.abc import Mapping
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore
from time import monotonic
from typing import Any, BinaryIO

MAX_LOCAL_HTTP_BODY_BYTES = 1024 * 1024
_LOOPBACK_NAMES = ("127.0.0.1", "localhost")
_Headers = Message | Mapping[str, str]


class BoundedLocalHTTPServer(ThreadingHTTPServer):
    request_timeout_sec = 10.0
    max_concurrent_requests = 16

    def __init__(self, server_address: tuple[str, int], handler: type[BaseHTTPRequestHandler]):
        self.session_token = secrets.token_hex(32)
        self._request_slots = BoundedSemaphore(self.max_concurrent_requests)
        super().__init__(server_address, handler)

    def get_request(self) -> tuple[socket.socket, Any]:
        request, address = super().get_request()
        request.settimeout(self.request_timeout_sec)
        return request, address

    def process_request(self, request: socket.socket, client_address: Any) -> None:
        if not self._request_slots.acquire(blocking=False):
            body = _json_bytes({"ok": False, "error": "Server busy"})
            response = (
                "HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n"
                + "".join(f"{name}: {value}\r\n" for name, value in _response_headers(
                    "application/json; charset=utf-8", body
                ))
                + "\r\n"
            ).encode("ascii")
            try:
                request.settimeout(0.1)
                request.sendall(response + body)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()


def _response_headers(content_type: str, body: bytes) -> tuple[tuple[str, str], ...]:
    return (
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    )


def send_response(
    handler: BaseHTTPRequestHandler, status: int, content_type: str, body: bytes,
    *, close_connection: bool = False,
) -> None:
    handler.send_response(status)
    for name, value in _response_headers(content_type, body):
        handler.send_header(name, value)
    if close_connection:
        handler.close_connection = True
        handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)
    if close_connection and status in (HTTPStatus.FORBIDDEN, HTTPStatus.REQUEST_ENTITY_TOO_LARGE):
        _finish_rejection(handler)


def _finish_rejection(handler: BaseHTTPRequestHandler) -> None:
    connection = handler.connection
    try:
        handler.wfile.flush()
        connection.shutdown(socket.SHUT_WR)
        if os.name != "nt":
            return

        # Give Windows clients that send before reading a brief window to finish.
        # Discard raw socket bytes only, independently of the declared body length.
        deadline = monotonic() + 0.1
        remaining = MAX_LOCAL_HTTP_BODY_BYTES + 64 * 1024
        while remaining:
            timeout = deadline - monotonic()
            if timeout <= 0:
                break
            connection.settimeout(timeout)
            chunk = connection.recv(min(remaining, 64 * 1024))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass


def _json_bytes(payload: dict[str, Any]) -> bytes:
    if payload.get("ok") is False:
        payload = dict(payload)
        payload.setdefault("error", payload.get("detail", "Request failed"))
        payload.setdefault("detail", payload["error"])
    return json.dumps(payload).encode("utf-8")


def send_json_response(
    handler: BaseHTTPRequestHandler, payload: dict[str, Any], status: int = 200,
    *, close_connection: bool = False,
) -> None:
    send_response(
        handler, status, "application/json; charset=utf-8", _json_bytes(payload),
        close_connection=close_connection,
    )


def send_console_html(handler: BaseHTTPRequestHandler, html: str) -> None:
    script = f"<script>window.__OPENPLAYTEST_CSRF_TOKEN__ = {json.dumps(handler.server.session_token)};</script>"
    head = re.search(r"<head\b[^>]*>", html, re.IGNORECASE)
    doctype = re.match(r"\s*<!doctype\b[^>]*>", html, re.IGNORECASE)
    offset = head.end() if head else doctype.end() if doctype else 0
    body = (html[:offset] + "\n" + script + "\n" + html[offset:]).encode("utf-8")
    send_response(handler, HTTPStatus.OK, "text/html; charset=utf-8", body)


def allowed_local_hosts(port: int) -> set[str]:
    hosts = {f"{name}:{port}" for name in _LOOPBACK_NAMES}
    if port == 80:
        hosts.update(_LOOPBACK_NAMES)
    return hosts


def allowed_local_origins(port: int) -> set[str]:
    return {f"http://{host}" for host in allowed_local_hosts(port)}


def _header_values(headers: _Headers, name: str) -> list[str]:
    if isinstance(headers, Message):
        return headers.get_all(name, [])
    return [value for key, value in headers.items() if key.lower() == name.lower()]


def is_allowed_local_request(
    headers: _Headers, port: int, require_origin_for_post: bool = False
) -> bool:
    """Validate loopback authority and any Origin. The caller knows the HTTP method."""
    hosts = _header_values(headers, "Host")
    if len(hosts) != 1 or hosts[0].lower() not in allowed_local_hosts(port):
        return False
    origins = _header_values(headers, "Origin")
    if not origins:
        return not require_origin_for_post
    if len(origins) != 1 or origins[0] not in allowed_local_origins(port):
        return False
    # Port 80 may be omitted in the browser's serialized origin.
    host = hosts[0].lower()
    if port == 80:
        return origins[0].removesuffix(":80") == f"http://{host.removesuffix(':80')}"
    return origins[0] == f"http://{host}"


def guard_request(handler: BaseHTTPRequestHandler, *, is_write: bool = False) -> bool:
    headers = handler.headers
    port = handler.server.server_port
    if is_allowed_local_request(headers, port, require_origin_for_post=is_write):
        return True
    if is_write:
        hosts = _header_values(headers, "Host")
        tokens = _header_values(headers, "X-OpenPlaytest-Token")
        if (
            len(hosts) == 1 and hosts[0].lower() in allowed_local_hosts(port)
            and len(tokens) == 1 and tokens[0].isascii()
            and secrets.compare_digest(tokens[0], handler.server.session_token)
        ):
            return True
    send_json_response(
        handler, {"ok": False, "error": "Expected a local request with a valid Origin or token"
                  if is_write else "Expected a local request"},
        HTTPStatus.FORBIDDEN, close_connection=True,
    )
    return False


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def read_json_body(
    rfile: BinaryIO, headers: _Headers, max_bytes: int = MAX_LOCAL_HTTP_BODY_BYTES,
    *, require_json: bool = False, allow_bodyless: bool = False,
) -> tuple[dict[str, Any], HTTPStatus | None, str | None]:
    """Read a bounded JSON object. A bodyless request supplies an empty object."""
    lengths = _header_values(headers, "Content-Length")
    if _header_values(headers, "Transfer-Encoding") or len(lengths) > 1:
        return {}, HTTPStatus.BAD_REQUEST, "Invalid request framing"
    length_header = lengths[0] if lengths else "0"
    if not length_header.isascii() or not length_header.isdecimal():
        return {}, HTTPStatus.BAD_REQUEST, "Invalid Content-Length"
    digits = length_header.lstrip("0") or "0"
    limit = str(max_bytes)
    if (len(digits), digits) > (len(limit), limit):
        return {}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body exceeds the size limit"
    length = int(digits)
    if require_json and (length or not allow_bodyless):
        types = _header_values(headers, "Content-Type")
        if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "application/json":
            return {}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Expected application/json"
    if length == 0:
        return {}, None, None
    try:
        data = rfile.read(length)
        if len(data) != length:
            return {}, HTTPStatus.BAD_REQUEST, "Incomplete request body"
        body = json.loads(data, parse_constant=_reject_json_constant)
    except (OSError, ValueError, RecursionError):
        return {}, HTTPStatus.BAD_REQUEST, "Invalid JSON body"
    if not isinstance(body, dict):
        return {}, HTTPStatus.BAD_REQUEST, "Expected a JSON object"
    return body, None, None
