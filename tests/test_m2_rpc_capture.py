"""Optional 1.1 RPC capture, fallback, negotiation, and engine source contracts."""

from __future__ import annotations

import base64
import struct
import unittest
import zlib
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from openplaytest.adapters.protocol import DEFAULT_CAPABILITIES, L2AdapterClient, L2AdapterServer
from openplaytest.core.capture import (
    ScreenCapturer,
    _decode_capture_png,
    _luminance_grid,
    compute_phash_from_grid,
    encode_rgb_to_png,
)
from openplaytest.types import FrameSample


@contextmanager
def connected_client(handlers=None, capabilities=None):
    server = L2AdapterServer(
        token="m2-test-token", handlers=handlers, capabilities=capabilities, require_token=True
    )
    server.start()
    client = L2AdapterClient(port=server.port, token="m2-test-token")
    try:
        client.ping()
        yield client
    finally:
        client.close()
        server.stop()


def capture_result(width=16, height=8, rgb=(12, 34, 56)):
    png = encode_rgb_to_png(width, height, bytes(rgb) * width * height)
    return {
        "width": width, "height": height, "format": "png",
        "data_b64": base64.b64encode(png).decode("ascii"),
    }


class RpcCaptureTests(unittest.TestCase):
    def test_server_to_capturer_frame_and_statistics(self):
        result = capture_result()
        handler = Mock(return_value=result)
        with connected_client({"capture_frame": handler}, capabilities=[]) as client:
            self.assertTrue(client.supports("capture_frame"))
            capturer = ScreenCapturer(adapter=client)
            with patch.object(capturer, "_grab") as grab:
                frame = capturer.capture(meta={"run": "test", "capture_source": "old"})
            grab.assert_not_called()
            handler.assert_called_once_with({"max_width": 960, "format": "png"})
            self.assertIsInstance(frame, FrameSample)
            self.assertGreater(frame.ts, 0)
            self.assertEqual((frame.width, frame.height), (16, 8))
            self.assertEqual(frame.image_format, "png")
            self.assertEqual(frame.image_bytes, base64.b64decode(result["data_b64"]))
            self.assertEqual(frame.mean_rgb, (12.0, 34.0, 56.0))
            self.assertEqual(frame.dominant_ratio, 1.0)
            self.assertEqual(frame.meta["capture_source"], "rpc_capture_frame")
            self.assertEqual(frame.meta["run"], "test")
            self.assertEqual(len(frame.phash), 16)
            self.assertEqual(
                frame.phash,
                compute_phash_from_grid(_luminance_grid(16, 8, bytes((12, 34, 56)) * 128)),
            )

    def assert_os_fallback(self, adapter):
        capturer = ScreenCapturer(backend="pillow", display=":test", adapter=adapter)
        metadata = {"run": "fallback"}
        with patch.object(capturer, "_grab", return_value=(8, 8, bytes((7, 8, 9)) * 64)) as grab:
            frame = capturer.capture(meta=metadata)
        grab.assert_called_once_with("pillow")
        self.assertEqual(frame.mean_rgb, (7.0, 8.0, 9.0))
        self.assertEqual(frame.meta["capture_backend"], "pillow")
        self.assertNotIn("capture_source", frame.meta)
        self.assertEqual(metadata, {"run": "fallback"})
        return frame

    def test_unsupported_capture_uses_os_without_optional_rpc(self):
        with connected_client() as client:
            with patch.object(client, "_request", side_effect=AssertionError("unexpected RPC")):
                self.assertIsNone(client.capture_frame())
                self.assert_os_fallback(client)

    def test_rpc_exception_and_none_response_fall_back(self):
        def fail(_params):
            raise RuntimeError("viewport unavailable")

        for handler in (fail, lambda _params: None):
            with self.subTest(handler=handler):
                with connected_client({"capture_frame": handler}) as client:
                    self.assert_os_fallback(client)

    def test_invalid_capture_payloads_fall_back(self):
        good = capture_result()
        cases = [
            None, {}, {**good, "data_b64": "not base64!"},
            {**good, "data_b64": base64.b64encode(b"not a PNG").decode("ascii")},
            {**good, "width": 999}, {**good, "format": "jpeg"},
            {**good, "data_b64": good["data_b64"][:-4]},
        ]
        for result in cases:
            with self.subTest(result=result):
                adapter = Mock()
                adapter.supports.return_value = True
                adapter.capture_frame.return_value = result
                self.assert_os_fallback(adapter)

    def test_supports_exception_falls_back(self):
        adapter = Mock()
        adapter.supports.side_effect = RuntimeError("disconnected")
        self.assert_os_fallback(adapter)

    def test_adapter_without_supports_falls_back(self):
        self.assert_os_fallback(object())

    def test_preference_and_explicit_synthetic_input(self):
        adapter = Mock()
        adapter.supports.return_value = True
        capturer = ScreenCapturer(display=":test", backend="pillow", prefer_in_game_capture=False)
        capturer.set_adapter(adapter)
        with patch.object(capturer, "_grab", return_value=(8, 8, bytes(192))) as grab:
            capturer.capture()
        grab.assert_called_once()
        adapter.supports.assert_not_called()
        capturer.prefer_in_game_capture = True
        with patch.object(capturer, "_grab") as grab:
            frame = capturer.capture(synthetic_rgb=(10, 20, 30))
        grab.assert_not_called()
        adapter.capture_frame.assert_not_called()
        self.assertEqual(frame.mean_rgb, (10.0, 20.0, 30.0))

    def test_capture_client_forwards_explicit_parameters(self):
        handler = Mock(return_value=capture_result())
        with connected_client({"capture_frame": handler}) as client:
            self.assertEqual(client.capture_frame(max_width=320, fmt="png"), handler.return_value)
        handler.assert_called_once_with({"max_width": 320, "format": "png"})

    def test_capabilities_without_optional_handlers_keep_defaults(self):
        with connected_client() as client:
            self.assertEqual(client.server_capabilities, DEFAULT_CAPABILITIES)
        with connected_client({"get_state": lambda _: {}}, capabilities=["get_state"]) as client:
            self.assertEqual(client.server_capabilities, ("get_state",))

    def test_time_scale_negotiation_and_float_parameter(self):
        handler = Mock(side_effect=lambda params: {"ok": True, "scale": params["scale"]})
        with connected_client({"set_time_scale": handler}, capabilities=["get_state"]) as client:
            self.assertEqual(client.server_capabilities, ("get_state", "set_time_scale"))
            self.assertEqual(client.set_time_scale(2), {"ok": True, "scale": 2.0})
            handler.assert_called_once_with({"scale": 2.0})
            self.assertIsInstance(handler.call_args.args[0]["scale"], float)

    def test_optional_capabilities_are_added_once(self):
        handlers = {"capture_frame": lambda _: capture_result(), "set_time_scale": lambda _: {"ok": True}}
        with connected_client(handlers, capabilities=["capture_frame"]) as client:
            self.assertEqual(client.server_capabilities, ("capture_frame", "set_time_scale"))

    def test_legacy_and_older_11_do_not_infer_optional_capabilities(self):
        replies = [
            {"pong": True},
            {"pong": True, "protocol_version": "1.1", "capabilities": list(DEFAULT_CAPABILITIES)},
            {"pong": True, "protocol_version": "1.1", "capabilities": []},
        ]
        for reply in replies:
            with self.subTest(reply=reply):
                with connected_client({"ping": lambda _, reply=reply: reply}) as client:
                    with patch.object(client, "_request", side_effect=AssertionError("unexpected RPC")):
                        self.assertIsNone(client.capture_frame())
                        self.assertEqual(client.set_time_scale(2), {"ok": False, "supported": False})

    def test_optional_methods_use_existing_token_authentication(self):
        handler = Mock(return_value=capture_result())
        with connected_client({"capture_frame": handler, "set_time_scale": handler}) as client:
            client.token = "wrong-token"
            with self.assertRaisesRegex(RuntimeError, "Invalid token"):
                client.capture_frame()
            with self.assertRaisesRegex(RuntimeError, "Invalid token"):
                client.set_time_scale(2)
        handler.assert_not_called()


class PngDecodeTests(unittest.TestCase):
    def test_rgb_and_rgba_all_filters_without_image_libraries(self):
        def chunk(kind, payload):
            data = kind + payload
            return struct.pack(">I", len(payload)) + data + struct.pack(">I", zlib.crc32(data))

        for channels in (3, 4):
            rows = [bytes((x * 31 + y * 17) % 256 for x in range(9 * channels)) for y in range(5)]
            scanlines = bytearray()
            previous = bytes(9 * channels)
            for filter_type, row in enumerate(rows):
                scanlines.append(filter_type)
                for x, value in enumerate(row):
                    left = row[x - channels] if x >= channels else 0
                    above = previous[x]
                    corner = previous[x - channels] if x >= channels else 0
                    estimate = left + above - corner
                    distances = (abs(estimate - left), abs(estimate - above), abs(estimate - corner))
                    paeth = (left, above, corner)[distances.index(min(distances))]
                    predictor = (0, left, above, (left + above) // 2, paeth)[filter_type]
                    scanlines.append((value - predictor) & 255)
                previous = row
            png = b"\x89PNG\r\n\x1a\n" + chunk(
                b"IHDR", struct.pack(">IIBBBBB", 9, 5, 8, 2 if channels == 3 else 6, 0, 0, 0)
            ) + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b"")
            expected = bytes(value for row in rows for x, value in enumerate(row) if x % channels < 3)
            self.assertEqual(_decode_capture_png(png), (9, 5, expected))
            adapter = Mock()
            adapter.supports.return_value = True
            adapter.capture_frame.return_value = {
                "width": 9, "height": 5, "format": "png",
                "data_b64": base64.b64encode(png).decode("ascii"),
            }
            frame = ScreenCapturer(adapter=adapter).capture()
            self.assertEqual(frame.meta["capture_source"], "rpc_capture_frame")
            self.assertEqual(frame.phash, compute_phash_from_grid(_luminance_grid(9, 5, expected)))
            self.assertEqual(
                frame.mean_rgb,
                tuple(sum(expected[channel::3]) / 45 for channel in range(3)),
            )
            colors = Counter(tuple(expected[x : x + 3]) for x in range(0, len(expected), 3))
            self.assertEqual(frame.dominant_ratio, max(colors.values()) / 45)

    def test_single_pixel_and_bad_checksum(self):
        png = encode_rgb_to_png(1, 1, bytes((1, 2, 3)))
        self.assertEqual(_decode_capture_png(png), (1, 1, bytes((1, 2, 3))))
        damaged = bytearray(png)
        damaged[29] ^= 1
        with self.assertRaises(ValueError):
            _decode_capture_png(bytes(damaged))


class EngineSourceContractTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1] / "src" / "openplaytest" / "adapters"

    def assert_contract(self, relative_path, markers):
        source = (self.root / relative_path).read_text(encoding="utf-8")
        for marker in markers:
            with self.subTest(path=relative_path, marker=marker):
                self.assertIn(marker, source)
        self.assertGreaterEqual(source.count('"capture_frame"'), 2)
        self.assertGreaterEqual(source.count('"set_time_scale"'), 2)
        return source

    def test_godot_capture_scale_and_security(self):
        self.assert_contract("godot4/openplaytest_adapter.gd", [
            'OS.is_debug_build()', 'OPENPLAYTEST_ADAPTER_ENABLED',
            'OPENPLAYTEST_ADAPTER_TOKEN', '_token.is_empty()', 'supplied_token != _token',
            '_server.listen(port, "127.0.0.1")',
            'get_viewport().get_texture().get_image()', 'image.resize(',
            'save_png_to_buffer()', 'Marshalls.raw_to_base64',
            'Engine.time_scale = clamp(float(scale), 0.1, 10.0)',
            'DisplayServer.get_name() == "headless"',
        ])

    def test_unity_capture_main_thread_scale_and_security(self):
        source = self.assert_contract("unity/OpenPlaytestAdapter.cs", [
            '#if DEVELOPMENT_BUILD || UNITY_EDITOR', 'OPENPLAYTEST_ADAPTER_ENABLED',
            'OPENPLAYTEST_ADAPTER_TOKEN', 'string.IsNullOrEmpty(token)',
            'string.Equals(token, request.token, StringComparison.Ordinal)', 'IPAddress.Loopback',
            'StartCoroutine(Respond(client, line))', 'new WaitForEndOfFrame()',
            'ScreenCapture.CaptureScreenshotAsTexture()', 'EncodeToPNG()',
            'Convert.ToBase64String', 'Time.timeScale = Mathf.Clamp(parameters.scale, 0.1f, 10f)',
            'Application.isBatchMode', 'Destroy(source)', 'Destroy(resized)',
        ])
        self.assertLess(source.index('yield return new WaitForEndOfFrame()'), source.index('Dispatch(line)'))

    def test_unreal_capture_scale_and_security(self):
        self.assert_contract("unreal5/OpenPlaytestAdapter.cpp", [
            '#if !UE_BUILD_SHIPPING', 'OPENPLAYTEST_ADAPTER_ENABLED',
            'OPENPLAYTEST_ADAPTER_TOKEN', 'Token.IsEmpty()', '!TokensMatch(Token, SuppliedToken)',
            'Address->SetIp(0x7F000001u)', 'check(IsInGameThread())',
            'Viewport->ReadPixels(Pixels)', 'FImageUtils::CompressImageArray', 'FBase64::Encode(Png)',
            'WorldSettings->SetTimeDilation(', 'FMath::Clamp(Scale, 0.1, 10.0)',
            '!FApp::CanEverRender() || !Viewport', 'Viewport capture unavailable',
        ])
