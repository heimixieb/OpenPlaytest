from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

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


def test_default_ping_without_handlers_advertises_standard_capabilities() -> None:
    with running_client(L2AdapterServer()) as client:
        assert client.ping()["capabilities"] == list(DEFAULT_CAPABILITIES)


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


@pytest.mark.parametrize(
    ("adapter", "version_field", "capabilities_field"),
    [
        (
            "godot4/openplaytest_adapter.gd",
            r'"protocol_version":\s*"1\.1"',
            r'"capabilities":\s*\[([^\]]*)\]',
        ),
        (
            "unity/OpenPlaytestAdapter.cs",
            r'\bprotocol_version\s*=\s*"1\.1"',
            r"\bcapabilities\s*=\s*\{([^}]*)\}",
        ),
        (
            "unreal5/OpenPlaytestAdapter.cpp",
            r'SetStringField\(TEXT\("protocol_version"\),\s*TEXT\("1\.1"\)\)',
            r'SetArrayField\(TEXT\("capabilities"\),\s*\{([^}]*)\}',
        ),
    ],
)
def test_engine_adapter_capability_contract(
    adapter: str, version_field: str, capabilities_field: str
) -> None:
    adapters = Path(__file__).resolve().parents[1] / "src" / "openplaytest" / "adapters"
    source = (adapters / adapter).read_text(encoding="utf-8")

    assert re.search(version_field, source)
    capabilities = re.search(capabilities_field, source)
    assert capabilities is not None
    actual = set(re.findall(r'"([a-z_]+)"', capabilities[1]))
    assert set(DEFAULT_CAPABILITIES).issubset(actual)
    assert {"capture_frame", "set_time_scale"}.issubset(actual)
