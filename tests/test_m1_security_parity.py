"""Security contracts shared by the engine adapters and Python transport."""

import hmac
import json
import re
import socket
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, Mock, call

import pytest

from openplaytest.adapters import protocol
from openplaytest.adapters.protocol import L2AdapterClient, L2AdapterServer

_ADAPTERS = Path(__file__).resolve().parents[1] / "src/openplaytest/adapters"
_LITERAL = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
_C_TOKEN = re.compile(_LITERAL + r"|[A-Za-z_]\w*|\d[\w.]*|==|!=|&&|\|\||->|::|\S")


def _without_comments(source, *, godot=False):
    comment = r"\#[^\n]*" if godot else r"//[^\n]*|/\*[\s\S]*?\*/"

    def replace(match):
        if match[1] is not None:
            return match[1]
        return re.sub(r"[^\n]", " ", match[2])

    return re.sub(
        f"({_LITERAL})|({comment})", replace, source
    )


def _condition(expression, symbols):
    # These adapters use boolean symbols, negation, and conjunction/disjunction.
    expression = expression.strip()
    if "||" in expression:
        return any(_condition(part, symbols) for part in expression.split("||"))
    if "&&" in expression:
        return all(_condition(part, symbols) for part in expression.split("&&"))
    if expression.startswith("!"):
        return not _condition(expression[1:], symbols)
    assert re.fullmatch(r"\w+", expression), expression
    return expression == "1" or expression in symbols


def _active_tokens(relative_path, *symbols):
    source = _without_comments((_ADAPTERS / relative_path).read_text(encoding="utf-8"))
    active = True
    branches = []
    lines = []
    for line in source.splitlines():
        directive = re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)", line)
        if directive is None:
            if active and not line.lstrip().startswith("#"):
                lines.append(line)
            continue
        command, expression = directive.groups()
        if command in {"if", "ifdef", "ifndef"}:
            taken = _condition(expression, symbols)
            if command == "ifndef":
                taken = not taken
            branches.append((active, taken))
            active = active and taken
        elif command == "endif":
            active, _ = branches.pop()
        else:
            parent, taken = branches.pop()
            selected = not taken and (command == "else" or _condition(expression, symbols))
            branches.append((parent, taken or selected))
            active = parent and selected
    assert not branches, relative_path
    return tuple(_C_TOKEN.findall("\n".join(lines)))


def _closing(tokens, start):
    opening = tokens[start]
    closing = {"(": ")", "{": "}"}[opening]
    depth = 0
    for index in range(start, len(tokens)):
        depth += (tokens[index] == opening) - (tokens[index] == closing)
        if depth == 0:
            return index
    pytest.fail(f"Unclosed {opening} block starting near {' '.join(tokens[start - 5:start])}")


def _function(tokens, name):
    signature = tuple(_C_TOKEN.findall(name))
    matches = []
    for start in _positions(tokens, name + "("):
        end = _closing(tokens, start + len(signature))
        if tokens[end + 1:end + 2] == ("{",):
            matches.append(tokens[end + 2:_closing(tokens, end + 1)])
    assert len(matches) == 1, f"Expected one active definition of {name}, got {len(matches)}"
    return matches[0]


def _positions(tokens, fragment):
    needle = tuple(_C_TOKEN.findall(fragment))
    return [
        index for index in range(len(tokens) - len(needle) + 1)
        if tokens[index:index + len(needle)] == needle
    ]


def _ordered(tokens, *fragments):
    previous = -1
    for fragment in fragments:
        positions = _positions(tokens, fragment)
        assert len(positions) == 1, f"Expected one occurrence of {fragment} in the active scope"
        assert positions[0] > previous, f"Out of order in the active scope: {fragment}"
        previous = positions[0]


def _reachable_body(tokens):
    """Keep nested scopes and discard literal false branches and code after an unconditional exit."""
    reachable = []
    start = 0
    while start < len(tokens):
        token = tokens[start]
        if token == "(":
            end = _closing(tokens, start)
            reachable.extend(tokens[start:end + 1])
            start = end + 1
            continue
        if token == "{":
            end = _closing(tokens, start)
            nested = _reachable_body(tokens[start + 1:end])
            if tuple(reachable[-4:]) not in {("if", "(", "false", ")"), ("if", "(", "0", ")")}:
                reachable.extend(("{", *nested, "}"))
            start = end + 1
            continue
        reachable.append(token)
        if token in {"return", "throw"} and (start == 0 or tokens[start - 1] in {";", "}"}):
            while start + 1 < len(tokens) and tokens[start + 1] != ";":
                start += 1
                reachable.append(tokens[start])
            return (*reachable, ";")
        start += 1
    return tuple(reachable)


def _gd_function(source, name):
    match = re.search(rf"(?m)^func\s+{re.escape(name)}\s*\(", source)
    assert match is not None, name
    lines = source[match.start():].splitlines()[1:]
    statements = []
    continuation = 0
    for raw in lines:
        code = raw.strip()
        if not code:
            continue
        indent = len(raw.expandtabs(8)) - len(raw.lstrip().expandtabs(8))
        if not continuation and indent == 0:
            break
        tokens = tuple(_C_TOKEN.findall(code))
        if continuation:
            statements[-1] = (statements[-1][0], statements[-1][1] + tokens)
        else:
            statements.append((indent, tokens))
        continuation += sum((token in {"(", "[", "{"}) - (token in {")", "]", "}"}) for token in tokens)
    body = []
    stopped = []
    for indent, tokens in statements:
        while stopped and indent < stopped[-1][0]:
            stopped.pop()
        if stopped and (indent > stopped[-1][0] or stopped[-1][1]):
            continue
        if stopped:
            stopped.pop()
        if tokens in {("if", "false", ":"), ("if", "0", ":")}:
            stopped.append((indent, False))
            continue
        body.append((indent, tokens))
        if tokens[0] == "return":
            stopped.append((indent, True))
    return body


def _gd_top(body):
    indent = min(depth for depth, _ in body)
    statements = []
    for depth, tokens in body:
        if depth == indent:
            statements.extend(tokens)
            if tokens[0] == "return":
                break
    return tuple(statements)


def _gd_guard(body, condition, exit_statement):
    indent = min(depth for depth, _ in body)
    signature = tuple(_C_TOKEN.findall(f"if {condition}:"))
    matches = [index for index, line in enumerate(body) if line == (indent, signature)]
    assert len(matches) == 1, condition
    assert _positions(_gd_top(_gd_children(body, matches[0])), exit_statement), condition


def _c_guard(tokens, condition, *, reply=None):
    branch, _ = _c_if(tokens, condition)
    direct = _c_top(branch)
    if reply is None:
        assert direct[-2:] == ("return", ";")
    else:
        _ordered(direct, reply, "return;")


def _c_if(tokens, condition):
    (start,) = _positions(tokens, f"if ({condition})")
    after = _closing(tokens, start + 1) + 1
    if tokens[after] == "{":
        end = _closing(tokens, after)
        return tokens[after + 1:end], end + 1
    end = after + tokens[after:].index(";") + 1
    return tokens[after:end], end


def _c_top(tokens):
    flat = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in {"{", "("}:
            end = _closing(tokens, index)
            flat.extend(tokens[index:end + 1] if token == "(" else ("{", "}"))
            index = end + 1
        else:
            flat.append(token)
            index += 1
    return tuple(flat)


def _c_block(tokens, header):
    (start,) = _positions(tokens, header + " {")
    opening = start + len(_C_TOKEN.findall(header))
    return tokens[opening + 1:_closing(tokens, opening)]


def _gd_children(body, start):
    indent = body[start][0]
    children = []
    for line in body[start + 1:]:
        if line[0] <= indent:
            break
        children.append(line)
    return children


def test_godot_adapter_security_and_optional_dispatch():
    source = _without_comments(
        (_ADAPTERS / "godot4/openplaytest_adapter.gd").read_text(encoding="utf-8"),
        godot=True,
    )
    startup = _gd_function(source, "_ready")
    opt_in = 'not OS.is_debug_build() or OS.get_environment("OPENPLAYTEST_ADAPTER_ENABLED") != "1"'
    _gd_guard(startup, opt_in, "return")
    _gd_guard(startup, "_token.is_empty()", "return")
    _ordered(
        _gd_top(startup), f"if {opt_in}:",
        '_token = OS.get_environment("OPENPLAYTEST_ADAPTER_TOKEN").to_utf8_buffer()',
        "if _token.is_empty():", '_server.listen(port, "127.0.0.1")', "set_process(true)",
    )

    dispatch = _gd_function(source, "_dispatch")
    auth = "not supplied_token is String or not _constant_time_equals(_token, supplied_token.to_utf8_buffer())"
    _gd_guard(dispatch, auth, "return _reply(id, null,")
    _ordered(_gd_top(dispatch), f"if {auth}:", "entry.authenticated = true", "match method:")
    wire = _gd_top(_gd_function(source, "_poll_peer"))
    _ordered(wire, "_dispatch(buffer.slice(0, newline).get_string_from_utf8(), entry)")
    compare = _gd_function(source, "_constant_time_equals")
    loop = "for index in range(expected.size()):"
    _ordered(_gd_top(compare), "expected.size() ^ supplied.size()", loop,
             "return difference == 0")
    (loop_start,) = [index for index, (_, line) in enumerate(compare) if _positions(line, loop)]
    _ordered(_gd_top(_gd_children(compare, loop_start)), "difference |= expected[index] ^ value")

    match_indent = min(depth for depth, _ in dispatch)
    (match_start,) = [
        index for index, line in enumerate(dispatch)
        if line == (match_indent, ("match", "method", ":"))
    ]
    cases = _gd_children(dispatch, match_start)
    case_indent = min(depth for depth, _ in cases)
    (ping_start,) = [
        index for index, line in enumerate(cases) if line == (case_indent, ('"ping"', ":"))
    ]
    _ordered(_gd_top(_gd_children(cases, ping_start)), '"capabilities":', '"capture_frame"', '"set_time_scale"')
    for method, action in (
        ("capture_frame", "_capture_frame(id, params)"),
        ("set_time_scale", "Engine.time_scale = clamp(float(scale), 0.05, 20.0)"),
    ):
        (case_start,) = [
            index for index, line in enumerate(cases) if line == (case_indent, (f'"{method}"', ":"))
        ]
        _ordered(_gd_top(_gd_children(cases, case_start)), action)
    capture_body = _gd_function(source, "_capture_frame")
    capture = _gd_top(capture_body)
    _ordered(capture, 'DisplayServer.get_name() == "headless"', "get_viewport().get_texture()",
             "texture.get_image()", "image.save_png_to_buffer()", "Marshalls.raw_to_base64(png)")
    _ordered(tuple(token for _, line in capture_body for token in line), "image.resize(")


@pytest.mark.parametrize("build", ["DEVELOPMENT_BUILD", "UNITY_EDITOR"])
def test_unity_adapter_security_and_optional_dispatch(build):
    path = "unity/OpenPlaytestAdapter.cs"
    release = _active_tokens(path)
    assert not _positions(release, "OnEnable(")
    assert not _positions(release, "new TcpListener(")
    tokens = _active_tokens(path, build)
    startup = _reachable_body(_function(tokens, "OnEnable"))
    opt_in = 'Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_ENABLED") != "1"'
    _c_guard(startup, opt_in)
    _c_guard(startup, "string.IsNullOrEmpty(configuredToken)")
    _ordered(_c_top(startup), f"if ({opt_in})", 'Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_TOKEN")',
             "if (string.IsNullOrEmpty(configuredToken))", "token = Utf8.GetBytes(configuredToken)",
             "new TcpListener(IPAddress.Loopback, port)", "try {")
    _ordered(_c_top(_c_block(startup, "try")), "listener.Start(MaxClients)")

    _ordered(_reachable_body(_function(tokens, "Poll")), "Respond(client, line)")
    dispatch = _reachable_body(_function(tokens, "Respond"))
    dispatch = _c_block(dispatch, "try")
    auth = "suppliedToken == null || !ConstantTimeEquals(token, Utf8.GetBytes(suppliedToken))"
    _c_guard(dispatch, auth, reply="QueueReply(client, id, null,")
    _ordered(_c_top(dispatch), f"if ({auth})", "client.Authenticated = true;", "switch (method)",
             "RunMethod(method, parameters)")
    cases = _c_block(dispatch, "switch (method)")
    capture_case = _c_block(cases, 'case "capture_frame":')
    _ordered(_c_top(capture_case), "StartCoroutine(RespondWithCapture(client, id, parameters))")
    _ordered(_c_top(cases), 'case "capture_frame":', 'case "set_time_scale":',
             'ReadNumber(new WireJson(rawParams).ReadFields("scale"), "scale", double.NaN)')
    _ordered(_c_top(_reachable_body(_function(tokens, "ConstantTimeEquals"))),
             "expected.Length ^ supplied.Length", "index < expected.Length",
             "difference |= expected[index] ^", "return difference == 0")
    methods = _c_block(_function(tokens, "RunMethod"), "switch (method)")
    (start,) = _positions(methods, 'case "set_time_scale":')
    (end,) = _positions(methods, 'case "reload_or_relogin":')
    scale_case = methods[start:end]
    _ordered(scale_case, "Time.timeScale = parameters.scale;")
    _ordered(_reachable_body(_function(tokens, "RespondWithCapture")),
             "yield return new WaitForEndOfFrame()", "CaptureFrame(parameters)")
    capture = _reachable_body(_function(tokens, "CaptureFrame"))
    _ordered(capture, "Application.isBatchMode",
             "ScreenCapture.CaptureScreenshotAsTexture()", "image.EncodeToPNG()", "Convert.ToBase64String(png)")
    _ordered(_c_top(_c_block(capture, "finally")), "Destroy(resized)", "Destroy(source)")


def test_unreal_adapter_security_and_optional_dispatch():
    path = "unreal5/OpenPlaytestAdapter.cpp"
    shipping = _function(_active_tokens(path, "UE_BUILD_SHIPPING"), "UOpenPlaytestAdapterSubsystem::Initialize")
    assert not _positions(shipping, "Runtime->Start(")
    assert not _positions(shipping, 'TEXT("OPENPLAYTEST_ADAPTER_ENABLED")')
    tokens = _active_tokens(path)
    startup = _reachable_body(_function(tokens, "UOpenPlaytestAdapterSubsystem::Initialize"))
    opt_in = (
        'FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_ENABLED")) != TEXT("1") && '
        '!FParse::Param(FCommandLine::Get(), TEXT("OpenPlaytestAdapter"))'
    )
    _c_guard(startup, opt_in)
    _c_guard(startup, "Token.IsEmpty()")
    _ordered(_c_top(startup), f"if ({opt_in})", 'GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_TOKEN"))',
             "if (Token.IsEmpty())", "MoveTemp(Token)", "Runtime->Start(Port)")
    _ordered(_reachable_body(_function(tokens, "Start")),
             "Address->SetIp(0x7F000001u)", "Listener->Bind(*Address)", "Listener->Listen(MaxClients)")
    _ordered(_reachable_body(_function(tokens, "ReadRequest")), "HandleRequest(FString(Decoded.Length(), Decoded.Get()), Peer)")
    request = _reachable_body(_function(tokens, "HandleRequest"))
    auth = '!ReadString(*Request, TEXT("token"), SuppliedToken) || !TokensMatch(Token, SuppliedToken)'
    rejected, following = _c_if(request, auth)
    _ordered(_c_top(rejected), 'Error = TEXT("Invalid token");')
    assert request[following:following + 2] == ("else", "{")
    success = request[following + 2:_closing(request, following + 1)]
    _ordered(_c_top(success), "Peer.bAuthenticated = true;", 'ReadString(*Request, TEXT("method"), Method)')
    (dispatch_call,) = _positions(request, "Dispatch(Method,")
    (authenticated,) = _positions(request, "Peer.bAuthenticated = true;")
    assert authenticated < dispatch_call < _closing(request, following + 1)
    assert not _positions(rejected, "CaptureFrame(")
    dispatch = _reachable_body(_function(tokens, "Dispatch"))
    for method, actions in (
        ("capture_frame", ("CaptureFrame(World, Params, Result)",)),
        ("set_time_scale", ("WorldSettings->SetTimeDilation(", "FMath::Clamp(Scale, 0.05, 20.0)")),
    ):
        condition = f'Method.Equals(TEXT("{method}"), ESearchCase::CaseSensitive)'
        branch, _ = _c_if(dispatch, condition)
        _ordered(_c_top(branch), *actions)
    compare = _reachable_body(_function(tokens, "TokensMatch"))
    loop = "for (int32 Index = 0; Index < ExpectedBytes.Length(); ++Index)"
    _ordered(_c_top(compare), "ExpectedBytes.Length() ^ ReceivedBytes.Length()", loop, "return Difference == 0")
    _ordered(_c_top(_c_block(compare, loop)), "Difference = Difference |", "ExpectedBytes.Get()[Index]")
    _ordered(_reachable_body(_function(tokens, "CaptureFrame")), "check(IsInGameThread())",
             "!FApp::CanEverRender() || !Viewport", "Viewport->ReadPixels(Pixels)",
             "FImageUtils::CompressImageArray(", "FBase64::Encode(Png)")


@contextmanager
def _running_server(**options):
    with ExitStack() as stack:
        server = L2AdapterServer(**options)
        stack.callback(server.stop)
        server.start()
        yield server


@pytest.mark.parametrize("factory", [L2AdapterClient, L2AdapterServer])
def test_python_l2_rejects_non_loopback_hosts(factory):
    with pytest.raises(ValueError, match="loopback"):
        factory(host="192.0.2.1")


def test_python_l2_rejects_non_loopback_peer_before_sending(monkeypatch):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.getpeername.return_value = ("192.0.2.1", 19731)
    monkeypatch.setattr(protocol.socket, "create_connection", Mock(return_value=connection))

    with pytest.raises(RuntimeError, match="non-loopback peer"):
        L2AdapterClient(token="fixture-token").ping()

    connection.getpeername.assert_called_once_with()
    connection.sendall.assert_not_called()


@pytest.mark.parametrize("supplied_token", ["", "unexpected-token"])
def test_python_required_token_rejects_empty_configuration(supplied_token):
    handler = Mock()
    with _running_server(token="", require_token=True, handlers={"ping": handler}) as server:
        client = L2AdapterClient(port=server.port, token=supplied_token, timeout_sec=2)
        with pytest.raises(RuntimeError, match="Adapter token is required"):
            client.ping()
        handler.assert_not_called()


@pytest.mark.parametrize("require_token", [False, True])
def test_python_l2_uses_constant_time_token_check_before_handler(monkeypatch, require_token):
    token = "fixture-token"
    rejected_tokens = ("", "fixture-tokeN")
    compare = Mock(wraps=hmac.compare_digest)
    monkeypatch.setattr(protocol.hmac, "compare_digest", compare)
    handler = Mock(return_value={"pong": True, "protocol_version": "1.1"})
    with _running_server(token=token, require_token=require_token, handlers={"ping": handler}) as server:
        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as connection:
            connection.sendall(b'{"id":"bad-type","method":"ping","token":17}\n')
            with connection.makefile("rb") as wire:
                reply = json.loads(wire.readline())
        assert reply["id"] == "bad-type"
        assert reply["ok"] is False
        assert reply["error"] == "Invalid token"
        compare.assert_not_called()
        handler.assert_not_called()
        for rejected in rejected_tokens:
            client = L2AdapterClient(port=server.port, token=rejected, timeout_sec=2)
            with pytest.raises(RuntimeError, match="Invalid token"):
                client.ping()
            handler.assert_not_called()
        accepted = L2AdapterClient(port=server.port, token=token, timeout_sec=2)
        assert accepted.ping()["protocol_version"] == "1.1"
        handler.assert_called_once_with({})
        assert compare.call_args_list == [
            call(token.encode(), supplied.encode()) for supplied in (*rejected_tokens, token)
        ]


def test_python_l2_connection_cap_rejects_overflow_and_recovers():
    entered, release = Event(), Event()

    def hold(_):
        entered.set()
        assert release.wait(timeout=5.0)
        return {"pong": True}

    handler = Mock(side_effect=hold)
    with _running_server(token="cap-token", handlers={"ping": handler}, max_connections=1) as server:
        try:
            with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as connection:
                connection.sendall(b'{"id":"held","method":"ping","token":"cap-token"}\n')
                assert entered.wait(timeout=2.0)
                with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as overflow:
                    try:
                        assert overflow.recv(1) == b""
                    except ConnectionResetError:
                        pass
                handler.assert_called_once_with({})
                release.set()
                with connection.makefile("rb") as wire:
                    assert json.loads(wire.readline())["result"] == {"pong": True}
                    connection.shutdown(socket.SHUT_WR)
                    assert wire.readline() == b""
            # Wait for the server thread to remove the released slot after closing its socket.
            transport = server._server
            with transport.connections_changed:
                assert transport.connections_changed.wait_for(lambda: not transport.connections, timeout=2.0)
            assert L2AdapterClient(port=server.port, token="cap-token", timeout_sec=2).ping()["pong"] is True
            assert handler.call_args_list == [call({}), call({})]
        finally:
            release.set()


def test_python_loopback_demo_can_use_legacy_tokenless_mode():
    with _running_server() as server:
        client = L2AdapterClient(port=server.port, timeout_sec=2)
        assert client.ping()["pong"] is True
