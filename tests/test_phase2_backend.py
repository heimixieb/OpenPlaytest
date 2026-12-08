"""Regression tests for the phase 2 backend contracts."""

from __future__ import annotations

import base64
import json
import struct
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openplaytest.config import SentinelConfig
from openplaytest.core.blackbox import normalize_fingerprint
from openplaytest.core.capture import ScreenCapturer
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.core.vdd import check_vdd_readiness
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge
from openplaytest.types import FindingCategory, FrameSample, Severity

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aVv8AAAAASUVORK5CYII="
)


class Phase2BackendTest(unittest.TestCase):
    def test_png_encoding_and_capture(self) -> None:
        from openplaytest.core.capture import encode_rgb_to_png

        width, height = 3, 2
        rgb = (10, 20, 30)
        encoded = encode_rgb_to_png(width, height, bytes(rgb) * (width * height))
        self.assertEqual(encoded[:8], _PNG_MAGIC)
        chunks = []
        offset = len(_PNG_MAGIC)
        while offset < len(encoded):
            length, kind = struct.unpack_from(">I4s", encoded, offset)
            end = offset + 8 + length
            payload = encoded[offset + 8:end]
            (crc,) = struct.unpack_from(">I", encoded, end)
            self.assertEqual(crc, zlib.crc32(kind + payload))
            chunks.append((kind, payload))
            offset = end + 4
        self.assertEqual([kind for kind, _ in chunks], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack(">IIBBBBB", chunks[0][1]), (width, height, 8, 2, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[1][1]), (b"\x00" + bytes(rgb) * width) * height)
        self.assertEqual(chunks[2][1], b"")

        frame = ScreenCapturer(width=width, height=height).capture(synthetic_rgb=rgb)
        self.assertEqual(frame.image_format, "png")
        self.assertEqual((frame.width, frame.height), (width, height))
        self.assertEqual(frame.image_bytes, encoded)

    def test_telemetry_summary(self) -> None:
        config = SentinelConfig(min_fps=25.0, max_memory_growth_mb=64.0)
        summary = SentinelEngine(config).telemetry_summary()
        self.assertEqual(summary["fps_series"], [])
        self.assertEqual(summary["memory_series"], [])
        self.assertEqual(summary["min_fps_threshold"], 25.0)
        self.assertEqual(summary["memory_growth_threshold_mb"], 64.0)

    def test_fingerprint_ignores_error_prefix(self) -> None:
        category = FindingCategory.CLIENT_ERROR
        self.assertEqual(
            normalize_fingerprint("client", category, "[ERROR] AttributeError: x"),
            normalize_fingerprint("client", category, "AttributeError: x"),
        )

    def test_fingerprint_distinguishes_error_messages(self) -> None:
        category = FindingCategory.CLIENT_ERROR
        self.assertNotEqual(
            normalize_fingerprint("client", category, "AttributeError: missing inventory"),
            normalize_fingerprint("client", category, "AttributeError: missing journal"),
        )

    def test_vlm_parses_glitches_and_skips_similar_frames(self) -> None:
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                data = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, self.headers.get("Authorization"), json.loads(data)))
                if self.path != "/v1/chat/completions":
                    self.send_error(404)
                    return
                content = {
                    "glitches": [
                        {"severity": "P1", "title": "Blank menu", "detail": "Menu is hidden"},
                        {"severity": "P0", "title": "Invalid severity", "detail": "Ignored"},
                    ]
                }
                body = json.dumps(
                    {"choices": [{"message": {"content": f"```json\n{json.dumps(content)}\n```"}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        self.addCleanup(server.server_close)
        worker.start()
        self.addCleanup(worker.join, timeout=3.0)
        self.addCleanup(server.shutdown)
        judge = VLMVisualJudge(
            VLMJudgeConfig(
                base_url=f"http://127.0.0.1:{server.server_port}/v1/",
                model="mock-vision",
                api_key="mock-key",
                timeout_sec=2.0,
            )
        )
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00", image_bytes=_ONE_PIXEL_PNG)
        findings = judge.judge_frame(frame, context_hint="Pause menu")
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding.severity, Severity.P1)
        self.assertEqual(finding.category, FindingCategory.VISUAL_GLITCH)
        self.assertEqual(finding.title, "Blank menu")
        self.assertEqual(finding.sample_message, "Menu is hidden")
        self.assertEqual(finding.source, "vlm_judge")
        self.assertEqual((finding.first_seen_ts, finding.last_seen_ts), (10.0, 10.0))
        self.assertEqual(judge.judge_frame(frame), [])
        self.assertEqual(len(requests), 1)
        path, auth, payload = requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer mock-key")
        self.assertEqual(payload["model"], "mock-vision")
        text, image = payload["messages"][0]["content"]
        self.assertIn("Pause menu", text["text"])
        prefix, encoded_image = image["image_url"]["url"].split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        self.assertEqual(base64.b64decode(encoded_image), _ONE_PIXEL_PNG)

    def test_vdd_readiness_structure(self) -> None:
        readiness = check_vdd_readiness()
        self.assertIsInstance(readiness["os"], str)
        self.assertIsInstance(readiness["monitors"], list)
        self.assertIsInstance(readiness["vdd_installed"], bool)
        self.assertIsInstance(readiness["hints"], list)


if __name__ == "__main__":
    unittest.main()
