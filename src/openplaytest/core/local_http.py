"""Request guards for the loopback-only HTTP consoles."""

from __future__ import annotations

import json
from collections.abc import Mapping
from email.message import Message
from http import HTTPStatus
from typing import Any, BinaryIO

MAX_LOCAL_HTTP_BODY_BYTES = 1024 * 1024
_LOOPBACK_NAMES = ("127.0.0.1", "localhost")
_Headers = Message | Mapping[str, str]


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


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def read_json_body(
    rfile: BinaryIO, headers: _Headers, max_bytes: int = MAX_LOCAL_HTTP_BODY_BYTES
) -> tuple[dict[str, Any], HTTPStatus | None, str | None]:
    """Read a bounded JSON object. A bodyless request supplies an empty object."""
    lengths = _header_values(headers, "Content-Length")
    if _header_values(headers, "Transfer-Encoding") or len(lengths) > 1:
        return {}, HTTPStatus.BAD_REQUEST, "Invalid request framing"
    if not lengths:
        return {}, None, None
    length_header = lengths[0]
    if not length_header.isascii() or not length_header.isdecimal():
        return {}, HTTPStatus.BAD_REQUEST, "Invalid Content-Length"
    digits = length_header.lstrip("0") or "0"
    limit = str(max_bytes)
    if (len(digits), digits) > (len(limit), limit):
        return {}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body exceeds the size limit"
    length = int(digits)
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
