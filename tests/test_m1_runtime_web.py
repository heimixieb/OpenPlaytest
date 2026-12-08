from __future__ import annotations

import json
import os
import subprocess
import sys
from http import HTTPStatus
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from openplaytest.core.inspector import InspectorWebServer
from openplaytest.core.local_http import (
    MAX_LOCAL_HTTP_BODY_BYTES,
    allowed_local_hosts,
    allowed_local_origins,
    is_allowed_local_request,
    read_json_body,
)
from openplaytest.core.recorder import LiveRecorderSession, RecorderWebServer, record_from_repro
from openplaytest.core.telemetry import get_process_tree_rss_mb


def test_local_http_authority() -> None:
    port = 8080
    assert allowed_local_hosts(port) == {"localhost:8080", "127.0.0.1:8080"}
    assert allowed_local_origins(port) == {"http://localhost:8080", "http://127.0.0.1:8080"}
    for host in allowed_local_hosts(port):
        assert is_allowed_local_request({"host": host, "origin": f"http://{host}"}, port, True)
        assert not is_allowed_local_request({"Host": host}, port, True)
    assert is_allowed_local_request({"Host": "localhost:80", "Origin": "http://localhost"}, 80)
    assert not is_allowed_local_request({"Host": "localhost"}, port)
    assert not is_allowed_local_request({"Host": "attacker.invalid:8080"}, port)
    assert not is_allowed_local_request(
        {"Host": "localhost:8080", "Origin": "http://127.0.0.1:8080"}, port
    )
    assert not is_allowed_local_request({"Host": "localhost:8080", "host": "localhost:8080"}, port)


def test_local_http_body_size_limit() -> None:
    limit = MAX_LOCAL_HTTP_BODY_BYTES
    body = BytesIO(b"{}" + b" " * (limit - 2))
    assert read_json_body(body, {"Content-Length": str(limit)}) == ({}, None, None)
    unread = BytesIO(b"unused")
    _, status, _ = read_json_body(unread, {"Content-Length": str(limit + 1)})
    assert status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    assert unread.tell() == 0


@pytest.mark.parametrize("body", [b"{", b"[]", b'{"value": NaN}', b"\xff"])
def test_local_http_rejects_invalid_json(body: bytes) -> None:
    _, status, _ = read_json_body(BytesIO(body), {"Content-Length": str(len(body))})
    assert status == HTTPStatus.BAD_REQUEST


def _request(
    port: int,
    method: str,
    path: str,
    body: dict | None = None,
    **headers: str,
) -> tuple[int, bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@pytest.mark.parametrize("console", ["inspector", "recorder"])
def test_web_servers_guard_host_origin_and_body(console: str, tmp_path: Path) -> None:
    if console == "inspector":
        adapter = SimpleNamespace(
            invoke_action=lambda action, params: {"ok": True},
            get_state=lambda: SimpleNamespace(to_dict=lambda: {}),
            dump_ui=lambda: [],
        )
        server = InspectorWebServer(adapter)
        endpoint = "/api/invoke"
        payload = {"action": "click"}
    else:
        server = RecorderWebServer(LiveRecorderSession(None, out_path=tmp_path / "demo.toml"))
        endpoint = "/api/save"
        payload = {}

    with server as web:
        port = web.port
        for name in ("localhost", "127.0.0.1"):
            host = f"{name}:{port}"
            origin = f"http://{host}"
            assert _request(port, "GET", "/", Host=host, Origin=origin)[0] == 200
            assert _request(port, "POST", endpoint, payload, Host=host, Origin=origin)[0] == 200
            status, _ = _request(
                port,
                "POST",
                endpoint,
                Host=host,
                Origin=origin,
                **{"Content-Length": str(MAX_LOCAL_HTTP_BODY_BYTES + 1)},
            )
            assert status == 413
            assert _request(port, "POST", endpoint, {}, Host=host, Origin="null")[0] == 403
        assert _request(port, "GET", "/", Host=f"foreign.invalid:{port}")[0] == 403
        assert _request(port, "POST", endpoint, {}, Host=f"foreign.invalid:{port}")[0] == 403
        assert _request(port, "POST", endpoint, {}, Origin="https://foreign.invalid")[0] == 403


def test_recorder_save_sandbox_and_nested_output(tmp_path: Path) -> None:
    output = tmp_path / "recordings" / "default.toml"
    outside = tmp_path / "outside.toml"
    session = LiveRecorderSession(None, out_path=output)
    with RecorderWebServer(session) as web:
        for path in ("../outside.toml", "nested/../inside.toml", str(outside)):
            assert _request(web.port, "POST", "/api/save", {"out_path": path})[0] == 403
        assert _request(web.port, "POST", "/api/save", {"out_path": "inside.txt"})[0] == 400
        assert _request(web.port, "POST", "/api/save", {})[0] == 200
        nested = output.parent / "nested" / "deeper" / "inside.toml"
        for path in ("nested/deeper/inside.toml", str(nested)):
            status, body = _request(web.port, "POST", "/api/save", {"out_path": path})
            assert status == 200
            assert Path(json.loads(body)["path"]) == nested.resolve()
            assert nested.read_text(encoding="utf-8") == session.to_toml()
    assert output.is_file()
    assert not outside.exists()


def test_recorder_save_rejects_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    directory = tmp_path / "recordings"
    directory.mkdir()
    try:
        (directory / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory symlinks are unavailable")
    session = LiveRecorderSession(None, out_path=directory / "default.toml")
    with RecorderWebServer(session) as web:
        assert _request(web.port, "POST", "/api/save", {"out_path": "link/escape.toml"})[0] == 403
    assert not (outside / "escape.toml").exists()


def test_record_from_repro_creates_parent_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "trace.json"
    monkeypatch.setattr("openplaytest.core.recorder.extract_steps_from_repro", lambda _: ([], source))
    output = tmp_path / "nested" / "replay.toml"
    toml, _, _ = record_from_repro(source, output)
    assert output.read_text(encoding="utf-8") == toml


@pytest.mark.skipif(
    sys.platform != "win32" and not sys.platform.startswith("linux"),
    reason="Process-tree RSS is available on Windows and Linux",
)
def test_process_tree_rss_current_process() -> None:
    rss = get_process_tree_rss_mb(os.getpid())
    assert rss is not None and rss > 0
    assert get_process_tree_rss_mb(0) is None


@pytest.mark.skipif(
    sys.platform != "win32" and not sys.platform.startswith("linux"),
    reason="Process-tree RSS is available on Windows and Linux",
)
def test_process_tree_rss_includes_child() -> None:
    parent_rss = get_process_tree_rss_mb(os.getpid())
    with subprocess.Popen(
        [sys.executable, "-c", "print('ready', flush=True); input()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stdout.readline().strip() == b"ready"
            child_rss = get_process_tree_rss_mb(child.pid)
            tree_rss = get_process_tree_rss_mb(os.getpid())
            assert parent_rss is not None and child_rss is not None and tree_rss is not None
            assert tree_rss >= parent_rss + child_rss * 0.5
        finally:
            if child.poll() is None:
                child.kill()
