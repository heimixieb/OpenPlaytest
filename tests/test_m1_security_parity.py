"""Security contracts shared by the engine adapters and Python transport."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from openplaytest.adapters.protocol import L2AdapterClient, L2AdapterServer

_ADAPTERS = Path(__file__).resolve().parents[1] / "src/openplaytest/adapters"


def test_godot_requires_debug_opt_in_and_token() -> None:
    source = (_ADAPTERS / "godot4/openplaytest_adapter.gd").read_text(encoding="utf-8")

    gate = (
        'if not OS.is_debug_build() or OS.get_environment("OPENPLAYTEST_ADAPTER_ENABLED")'
        ' != "1":\n\t\treturn'
    )
    token_guard = (
        '_token = OS.get_environment("OPENPLAYTEST_ADAPTER_TOKEN")\n'
        '\tif _token.is_empty():\n'
        '\t\tpush_warning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.")\n'
        '\t\treturn'
    )
    assert source.index(gate) < source.index(token_guard) < source.index('_server.listen(port, "127.0.0.1")')
    assert (
        'var supplied_token: Variant = request.get("token")\n'
        '\tif _token.is_empty() or not supplied_token is String or supplied_token != _token:\n'
        '\t\treturn _reply(id, null, "Invalid token")'
    ) in source
    assert 'not _token.is_empty()' not in source


def test_unity_requires_development_opt_in_and_token() -> None:
    source = (_ADAPTERS / "unity/OpenPlaytestAdapter.cs").read_text(encoding="utf-8")

    gate = (
        'if (Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_ENABLED") != "1")\n'
        '            return;'
    )
    token_guard = (
        'token = Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_TOKEN") ?? "";\n'
        '        if (string.IsNullOrEmpty(token))\n'
        '        {\n'
        '            Debug.LogWarning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.");\n'
        '            return;'
    )
    assert (
        source.rindex("#if DEVELOPMENT_BUILD || UNITY_EDITOR", 0, source.index(gate))
        < source.index(gate)
        < source.index(token_guard)
        < source.index("new TcpListener(IPAddress.Loopback, port)")
    )
    assert (
        'if (string.IsNullOrEmpty(token) || !string.Equals(token, request.token, StringComparison.Ordinal))\n'
        '            return Reply(request.id, null, "Invalid token");'
    ) in source
    assert "token.Length != 0" not in source


def test_unreal_requires_non_shipping_opt_in_and_token() -> None:
    source = (_ADAPTERS / "unreal5/OpenPlaytestAdapter.cpp").read_text(encoding="utf-8")
    startup = source.split("Super::Initialize(Collection);", 1)[1].split("#endif", 1)[0]

    gate = (
        'if (FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_ENABLED")) != TEXT("1") &&\n'
        '        !FParse::Param(FCommandLine::Get(), TEXT("OpenPlaytestAdapter")))\n'
        '    {\n'
        '        return;'
    )
    token_guard = (
        'FString Token = FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_TOKEN"));\n'
        '    if (Token.IsEmpty())\n'
        '    {\n'
        '        UE_LOG(LogTemp, Warning, TEXT("OpenPlaytest adapter requires a non-empty '
        'OPENPLAYTEST_ADAPTER_TOKEN"));\n'
        '        return;'
    )
    assert (
        startup.index("#if !UE_BUILD_SHIPPING")
        < startup.index(gate)
        < startup.index(token_guard)
        < startup.index("Runtime->Start(Port)")
    )
    assert "WITH_EDITOR" not in startup
    assert source.index("Address->SetIp(0x7F000001u)") < source.index("Listener->Bind(*Address)")
    assert (
        'else if (Token.IsEmpty() || !Request->TryGetStringField(TEXT("token"), SuppliedToken) ||\n'
        '                !TokensMatch(Token, SuppliedToken))\n'
        '            {\n'
        '                Error = TEXT("Invalid token");'
    ) in source


@pytest.mark.parametrize("supplied_token", ["", "unexpected-token"])
def test_python_required_token_rejects_empty_configuration(supplied_token: str) -> None:
    handler = Mock()
    server = L2AdapterServer(token="", require_token=True, handlers={"ping": handler})
    server.start()
    try:
        client = L2AdapterClient(port=server.port, token=supplied_token, timeout_sec=2)
        with pytest.raises(RuntimeError, match="Adapter token is required"):
            client.ping()
        handler.assert_not_called()
    finally:
        server.stop()


@pytest.mark.parametrize("require_token", [False, True])
def test_python_always_checks_a_configured_token(require_token: bool) -> None:
    server = L2AdapterServer(token="fixture-token", require_token=require_token)
    server.start()
    try:
        accepted = L2AdapterClient(port=server.port, token="fixture-token", timeout_sec=2)
        assert accepted.ping()["protocol_version"] == "1.1"
        for token in ("", "mismatched-token"):
            rejected = L2AdapterClient(port=server.port, token=token, timeout_sec=2)
            with pytest.raises(RuntimeError, match="Invalid token"):
                rejected.ping()
    finally:
        server.stop()


def test_python_loopback_demo_can_use_legacy_tokenless_mode() -> None:
    server = L2AdapterServer()
    server.start()
    try:
        client = L2AdapterClient(port=server.port, timeout_sec=2)
        assert client.ping()["pong"] is True
    finally:
        server.stop()
