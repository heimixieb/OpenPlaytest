from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from http import HTTPStatus
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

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
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _file_tree(root: Path) -> dict:
    entries = {
        path.relative_to(root): (
            ("symlink", path.readlink()) if path.is_symlink()
            else ("directory", path.stat().st_mtime_ns) if path.is_dir()
            else ("file", path.read_bytes(), path.stat().st_mtime_ns)
        )
        for path in root.rglob("*")
    }
    entries[Path(".")] = ("directory", root.stat().st_mtime_ns)
    return entries


def _assert_rejected(root, spy, expected_status, *args, **headers):
    before = _file_tree(root)
    calls = spy.call_count if spy is not None else None
    assert _request(*args, **headers)[0] == expected_status
    assert _file_tree(root) == before
    if spy is not None:
        assert spy.call_count == calls


@pytest.mark.parametrize("console", ["inspector", "recorder"])
def test_web_servers_guard_host_origin_and_body(console: str, tmp_path: Path) -> None:
    invoke = None
    if console == "inspector":
        invoke = Mock(return_value={"ok": True})
        adapter = SimpleNamespace(
            invoke_action=invoke,
            get_state=lambda: SimpleNamespace(to_dict=lambda: {}),
            dump_ui=lambda: [],
        )
        server = InspectorWebServer(adapter)
        endpoint = "/api/invoke"
        payload = {"action": "click"}
    else:
        output = tmp_path / "recordings" / "demo.toml"
        session = LiveRecorderSession(None, out_path=output)
        server = RecorderWebServer(session)
        endpoint = "/api/save"
        payload = {"out_path": "rejected/side-effect.toml"}
        output.parent.mkdir()
        output.write_bytes(b"# existing recording\n")

    with server as web:
        port = web.port
        for name in ("localhost", "127.0.0.1"):
            host = f"{name}:{port}"
            origin = f"http://{host}"
            status, page = _request(port, "GET", "/", Host=host, Origin=origin)
            assert status == 200
            token = re.search(rb'window\.__OPENPLAYTEST_CSRF_TOKEN__ = "([^"]+)"', page)
            assert token is not None
            valid_payload = payload if invoke is not None else {}
            assert _request(port, "POST", endpoint, valid_payload, Host=host, Origin=origin)[0] == 200
            assert _request(
                port, "POST", endpoint, valid_payload, Host=host,
                **{"X-OpenPlaytest-Token": token[1].decode("ascii")},
            )[0] == 200
            _assert_rejected(
                tmp_path, invoke, 413, port, "POST", endpoint, payload,
                Host=host,
                Origin=origin,
                **{"Content-Length": str(MAX_LOCAL_HTTP_BODY_BYTES + 1)},
            )
            _assert_rejected(
                tmp_path, invoke, 403, port, "POST", endpoint, payload, Host=host, Origin="null"
            )
            _assert_rejected(
                tmp_path, invoke, 403, port, "POST", endpoint, payload, Host=host,
                **{"X-OpenPlaytest-Token": "wrong-token"},
            )
        foreign = f"foreign.invalid:{port}"
        _assert_rejected(tmp_path, invoke, 403, port, "GET", "/", Host=foreign)
        _assert_rejected(tmp_path, invoke, 403, port, "POST", endpoint, payload, Host=foreign)
        _assert_rejected(
            tmp_path, invoke, 403, port, "POST", endpoint, payload, Origin="https://foreign.invalid"
        )
        if invoke is not None:
            assert invoke.call_count == 4
            assert all(call.args == ("click", {}) for call in invoke.call_args_list)
        else:
            assert output.read_text(encoding="utf-8") == session.to_toml()
            assert not (output.parent / "rejected").exists()


def test_recorder_save_sandbox_and_nested_output(tmp_path: Path) -> None:
    output = tmp_path / "recordings" / "default.toml"
    outside = tmp_path / "outside.toml"
    session = LiveRecorderSession(None, out_path=output)
    with RecorderWebServer(session) as web:
        headers = {"Origin": web.url}
        for path in ("../outside.toml", "nested/../inside.toml", str(outside)):
            _assert_rejected(
                tmp_path, None, 403, web.port, "POST", "/api/save", {"out_path": path}, **headers
            )
        assert _request(web.port, "POST", "/api/save", {"out_path": "inside.txt"}, **headers)[0] == 400
        assert _request(web.port, "POST", "/api/save", {}, **headers)[0] == 200
        nested = output.parent / "nested" / "deeper" / "inside.toml"
        for path in ("nested/deeper/inside.toml", str(nested)):
            status, body = _request(web.port, "POST", "/api/save", {"out_path": path}, **headers)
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
        _assert_rejected(
            tmp_path, None, 403, web.port, "POST", "/api/save",
            {"out_path": "link/escape.toml"}, Origin=web.url,
        )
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
    buffer_mib = 16
    program = (
        f"buffer = bytearray({buffer_mib} * 1024 * 1024)\n"
        "for offset in range(0, len(buffer), 4096):\n"
        "    buffer[offset] = 1\n"
        "print('ready', flush=True)\n"
        "input()\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", program],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert child.stdout is not None
        ready = Queue()
        reader = Thread(target=lambda: ready.put(child.stdout.readline()), daemon=True)
        reader.start()
        try:
            line = ready.get(timeout=5.0)
        except Empty:
            pytest.fail("Child did not report readiness within 5 seconds")
        assert line.strip() == b"ready"
        child_rss = get_process_tree_rss_mb(child.pid)
        tree_rss = get_process_tree_rss_mb(os.getpid())
        assert child_rss is not None and child_rss >= buffer_mib
        assert parent_rss is not None and tree_rss is not None
        # Allow a small sampling difference while requiring the known resident allocation.
        assert tree_rss - parent_rss >= buffer_mib - 2
    finally:
        try:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2.0)
        finally:
            if child.stdin is not None:
                child.stdin.close()
            if child.stdout is not None:
                child.stdout.close()
