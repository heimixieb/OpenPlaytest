from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

from openplaytest.adapters.protocol import DEFAULT_CAPABILITIES, L2AdapterClient, L2AdapterServer


@contextmanager
def running_client(server: L2AdapterServer) -> Iterator[L2AdapterClient]:
    server.start()
    try:
        yield L2AdapterClient(port=server.port)
    finally:
        server.stop()


def test_default_ping_advertises_registered_handlers() -> None:
    server = L2AdapterServer(handlers={"get_state": dict, "dump_ui": dict})
    with running_client(server) as client:
        reply = client.ping(timeout=1.0)

    assert reply["pong"] is True
    assert reply["protocol_version"] == "1.1"
    assert reply["capabilities"] == ["dump_ui", "get_state"]
    assert reply["engine"] == "python"
    assert reply["pid"] == os.getpid()


def test_default_ping_without_handlers_advertises_no_capabilities() -> None:
    with running_client(L2AdapterServer()) as client:
        assert client.ping()["capabilities"] == []


def test_custom_capabilities_and_engine() -> None:
    server = L2AdapterServer(
        handlers={"get_state": dict}, capabilities=("custom", "dump_ui"), engine="my-engine"
    )
    with running_client(server) as client:
        reply = client.ping()

    assert reply["capabilities"] == ["custom", "dump_ui"]
    assert reply["engine"] == "my-engine"


def test_connect_caches_negotiated_capabilities() -> None:
    with running_client(L2AdapterServer(capabilities=["get_state"])) as client:
        assert client.supports("dump_ui") is True
        assert client.connect() is True

    assert client.protocol_version == "1.1"
    assert client.server_capabilities == ("get_state",)
    assert client.server_info["capabilities"] == ["get_state"]
    assert client.capabilities_negotiated is True
    assert client.supports("get_state") is True
    assert client.supports("dump_ui") is False


def test_empty_capability_list_is_negotiated() -> None:
    with running_client(L2AdapterServer(capabilities=[])) as client:
        assert client.connect() is True

    assert client.server_capabilities == ()
    assert client.capabilities_negotiated is True
    assert client.supports("get_state") is False


def test_connect_to_legacy_ping_server() -> None:
    server = L2AdapterServer(handlers={"ping": lambda _: {"pong": True}})
    with running_client(server) as client:
        assert client.connect() is True

    assert client.server_info == {"pong": True}
    assert client.protocol_version == "1.0"
    assert client.server_capabilities == DEFAULT_CAPABILITIES
    assert client.capabilities_negotiated is False
    assert client.supports("get_state") is True


def test_negotiated_handlers_dispatch_over_rpc() -> None:
    capture = Mock(return_value={"format": "png", "width": 8, "height": 4})
    scale = Mock(return_value={"ok": True, "scale": 0.5})
    invoke = Mock(return_value={"ok": True})
    server = L2AdapterServer(
        handlers={"capture_frame": capture, "set_time_scale": scale, "invoke_action": invoke}
    )
    with running_client(server) as client:
        assert client.connect()
        assert client.server_capabilities == ("capture_frame", "invoke_action", "set_time_scale")
        assert client.capture_frame(max_width=8) == {"format": "png", "width": 8, "height": 4}
        assert client.set_time_scale(0.5) == {"ok": True, "scale": 0.5}
        assert client.invoke_action("open_bag", {"slot": 2}) == {"ok": True}
        with pytest.raises(RuntimeError, match="Unknown method: get_state"):
            client.get_state()

    capture.assert_called_once_with({"max_width": 8, "format": "png"})
    scale.assert_called_once_with({"scale": 0.5})
    invoke.assert_called_once_with({"slot": 2, "action": "open_bag"})


_ADAPTERS = Path(__file__).resolve().parents[1] / "src" / "openplaytest" / "adapters"
_CAPABILITIES = {*DEFAULT_CAPABILITIES, "capture_frame", "set_time_scale"}
_METHODS = {"ping", *_CAPABILITIES}
_QUOTED = r""" "(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' """.strip()


def _without_comments(source: str, *, godot: bool = False) -> str:
    comments = r"#[^\n]*" if godot else r"//[^\n]*|/\*[\s\S]*?\*/"

    def preserve_layout(match: re.Match[str]) -> str:
        return match[1] if match[1] is not None else re.sub(r"[^\n]", " ", match[0])

    return re.sub(rf"({_QUOTED})|{comments}", preserve_layout, source)


def _brace_body(source: str, declaration: str) -> str:
    start = re.search(declaration + r"\s*\{", source, re.M)
    assert start is not None, declaration
    depth = 1
    for token in re.finditer(rf"{_QUOTED}|[{{}}]", source[start.end():]):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if depth == 0:
                return source[start.end():start.end() + token.start()]
    pytest.fail(f"Unclosed body for {declaration}")


def _godot_function(source: str, name: str) -> str:
    body = re.search(rf"^func {name}\([^\n]*:\n((?:[ \t].*\n|\n)*)", source, re.M)
    assert body is not None, name
    return body[1]


def _assert_capabilities(ping: str, version: str, array: str) -> None:
    assert re.search(version, ping)
    capabilities = re.search(array, ping)
    assert capabilities is not None
    names = re.findall(r'"([a-z_]+)"', capabilities[1])
    assert sorted(names) == sorted(_CAPABILITIES)


def test_godot_adapter_capability_and_dispatch_contract() -> None:
    source = _without_comments(
        (_ADAPTERS / "godot4/openplaytest_adapter.gd").read_text(encoding="utf-8"), godot=True
    )
    ready = _godot_function(source, "_ready")
    assert re.search(r'OS\.get_environment\("OPENPLAYTEST_ADAPTER_PORT"\)', ready)
    dispatch = _godot_function(source, "_dispatch")
    match = re.search(r'^([ \t]+)match method:\s*\n', dispatch, re.M)
    assert match is not None
    branches = re.findall(rf'^{match[1]}[ \t]+"([a-z_]+)":\s*$', dispatch[match.end():], re.M)
    assert sorted(branches) == sorted(_METHODS)
    ping = re.search(r'^\s+"ping":\s*\n(.*?)(?=^\s+"get_state":)', dispatch, re.M | re.S)
    assert ping is not None
    _assert_capabilities(ping[1], r'"protocol_version":\s*"1\.1"', r'"capabilities":\s*\[([^\]]*)\]')


def test_unity_adapter_capability_and_dispatch_contract() -> None:
    source = _without_comments(
        (_ADAPTERS / "unity/OpenPlaytestAdapter.cs").read_text(encoding="utf-8")
    )
    startup = _brace_body(source, r"^\s*private void OnEnable\(\)")
    assert re.search(r'Environment\.GetEnvironmentVariable\("OPENPLAYTEST_ADAPTER_PORT"\)', startup)
    respond = _brace_body(source, r"^\s*private void Respond\(Client client, string line\)")
    run_method = _brace_body(
        source, r"^\s*private string RunMethod\(string method, ActionParameters parameters\)"
    )
    assert re.search(r"\bRunMethod\(method, parameters\)", respond)
    cases = r'^\s*case "([a-z_]+)":'
    wire_switch = _brace_body(respond, r"\bswitch \(method\)")
    runtime_switch = _brace_body(run_method, r"\bswitch \(method\)")
    wire_methods = set(re.findall(cases, wire_switch, re.M))
    runtime_methods = set(re.findall(cases, runtime_switch, re.M))
    assert wire_methods | runtime_methods == _METHODS
    assert re.search(r'case "ping":(?:(?!\bcase\b).)*ToJson\(new Ping\b', runtime_switch, re.S)
    ping = _brace_body(source, r"^\s*private sealed class Ping")
    _assert_capabilities(ping, r'\bprotocol_version\s*=\s*"1\.1"', r"\bcapabilities\s*=\s*\{([^}]*)\}")


def test_unreal_adapter_capability_and_dispatch_contract() -> None:
    source = _without_comments(
        (_ADAPTERS / "unreal5/OpenPlaytestAdapter.cpp").read_text(encoding="utf-8")
    )
    dispatch = _brace_body(source, r"^\s*FString Dispatch\([^)]*\)")
    methods = re.findall(r'\bif\s*\(\s*Method\.Equals\(TEXT\("([a-z_]+)"\)', dispatch)
    assert set(methods) == _METHODS
    ping = _brace_body(dispatch, r'\bif\s*\(Method\.Equals\(TEXT\("ping"\)[^{}]*')
    _assert_capabilities(
        ping,
        r'SetStringField\(TEXT\("protocol_version"\),\s*TEXT\("1\.1"\)\)',
        r'SetArrayField\(TEXT\("capabilities"\),\s*\{([^}]*)\}',
    )
