"""Offline tests for the shared chat completion client and its VLM caller."""

from __future__ import annotations

import http.client
import io
import json
import unittest
from hashlib import sha256
from typing import Any
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError

from openplaytest.core.llm_client import (
    LLMBudgetExceededError,
    LLMClientConfig,
    LLMClientError,
    OpenAICompatibleClient,
    extract_json_object,
)
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge
from openplaytest.types import FindingCategory, FrameSample, Severity


def completion(content: Any, **fields: Any) -> io.BytesIO:
    raw = {"choices": [{"message": {"content": content}}], **fields}
    return io.BytesIO(json.dumps(raw).encode("utf-8"))


def http_error(status: int) -> HTTPError:
    return HTTPError("http://example.invalid", status, "mock failure", None, io.BytesIO())


class LLMClientTest(unittest.TestCase):
    def test_extract_json_object(self) -> None:
        expected = {"nested": {"text": 'quoted "brace" } and backslash \\'}}
        encoded = json.dumps(expected)
        for text in (
            f"  {encoded}\n",
            f"```json\n{encoded}\n```",
            f"```\n{encoded}\n```",
            f"Result {{invalid}}: {encoded} and trailing prose {{ignored}}",
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_json_object(text), expected)
        for text in ('{"bad":}', '[{"valid": true}]', "no JSON"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                extract_json_object(text)

    def test_text_completion(self) -> None:
        client = OpenAICompatibleClient(
            LLMClientConfig(
                base_url="https://example.invalid/v1/",
                model="test-model",
                timeout_sec=4.0,
                temperature=0.5,
                max_tokens=40,
                extra_headers={"X-Trace": "test"},
            )
        )
        messages = [{"role": "user", "content": "Hello"}]
        raw = {"choices": [{"message": {"content": "Hi"}}], "model": "served-model"}
        raw["usage"] = {"total_tokens": 9}
        with patch("openplaytest.core.llm_client.urlopen") as transport:
            transport.return_value = io.BytesIO(json.dumps(raw).encode("utf-8"))
            response = client.chat_completion(messages, temperature=0.0)
        request = transport.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.invalid/v1/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_header("X-trace"), "test")
        self.assertEqual(transport.call_args.kwargs, {"timeout": 4.0})
        self.assertEqual(
            json.loads(request.data),
            {"model": "test-model", "messages": messages, "temperature": 0.0, "max_tokens": 40},
        )
        self.assertEqual(response.content, "Hi")
        self.assertEqual(response.raw, raw)
        self.assertEqual(response.model, "served-model")
        self.assertEqual(response.usage, {"total_tokens": 9})
        self.assertGreaterEqual(response.elapsed_sec, 0.0)
        self.assertIsNone(client.calls_remaining)

    def test_non_loopback_http_requires_opt_in(self) -> None:
        base_url = "http://example.invalid/v1"
        messages = [{"role": "user", "content": "Hello"}]
        transport = Mock(return_value=completion("Hi"))
        with patch.dict("os.environ", {}, clear=True):
            client = OpenAICompatibleClient(LLMClientConfig(base_url=base_url), transport=transport)
            with self.assertRaisesRegex(ValueError, "Refusing plaintext HTTP"):
                client.chat_completion(messages)
            transport.assert_not_called()

            client = OpenAICompatibleClient(
                LLMClientConfig(base_url=base_url, allow_insecure_http=True), transport=transport
            )
            self.assertEqual(client.chat_completion(messages).content, "Hi")
        self.assertEqual(transport.call_args.args[0].full_url, f"{base_url}/chat/completions")

    def test_multimodal_chat_json(self) -> None:
        transport = Mock(
            return_value=completion(
                [
                    {"type": "text", "text": '{"ok":'},
                    {"type": "refusal", "refusal": "ignored"},
                    {"type": "text", "text": "true}"},
                ]
            )
        )
        client = OpenAICompatibleClient(LLMClientConfig(), transport=transport)
        result, response = client.chat_json(
            "Inspect", system_prompt="Return JSON", images=[(b"pic", "JPG")], json_mode=True
        )
        self.assertEqual(result, {"ok": True})
        self.assertEqual(response.content, '{"ok":true}')
        payload = json.loads(transport.call_args.args[0].data)
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(
            payload["messages"],
            [
                {"role": "system", "content": "Return JSON"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Inspect"},
                        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,cGlj"}},
                    ],
                },
            ],
        )

    def test_json_mode_fallback_with_text_prompt(self) -> None:
        transport = Mock(side_effect=[http_error(400), completion("{}")])
        client = OpenAICompatibleClient(LLMClientConfig(max_retries=0), transport=transport)
        result, _ = client.chat_json("Return JSON", json_mode=True)
        self.assertEqual(result, {})
        first, second = [json.loads(attempt.args[0].data) for attempt in transport.call_args_list]
        self.assertEqual(first.pop("response_format"), {"type": "json_object"})
        self.assertEqual(first, second)
        self.assertEqual(second["messages"], [{"role": "user", "content": "Return JSON"}])
        self.assertEqual(client.calls_used, 2)

    def test_budget_counts_http_attempts(self) -> None:
        for json_mode, failure in ((False, OSError("offline")), (True, http_error(400))):
            with self.subTest(json_mode=json_mode):
                transport = Mock(side_effect=failure)
                client = OpenAICompatibleClient(LLMClientConfig(max_calls=1), transport=transport)
                self.assertEqual(client.calls_remaining, 1)
                with self.assertRaises(LLMBudgetExceededError):
                    client.chat_completion([], json_mode=json_mode)
                self.assertEqual(client.calls_used, 1)
                self.assertEqual(client.calls_remaining, 0)
                with self.assertRaises(LLMBudgetExceededError):
                    client.chat_completion([])
                transport.assert_called_once()

    def test_transient_errors_retry_with_exponential_backoff(self) -> None:
        transport = Mock(
            side_effect=[
                OSError("offline"),
                http.client.RemoteDisconnected(),
                http_error(503),
                http_error(429),
                completion("ok"),
            ]
        )
        client = OpenAICompatibleClient(
            LLMClientConfig(max_retries=4, retry_backoff_sec=0.25, max_calls=6),
            transport=transport,
        )
        with patch("openplaytest.core.llm_client.time.sleep") as sleep:
            self.assertEqual(client.chat_completion([]).content, "ok")
        self.assertEqual(sleep.call_args_list, [call(0.25), call(0.5), call(1.0), call(2.0)])
        self.assertEqual(transport.call_count, 5)
        self.assertEqual(client.calls_remaining, 1)

    def test_retry_limit_and_permanent_errors(self) -> None:
        for status, expected_attempts in ((503, 2), (401, 1), (400, 1)):
            with self.subTest(status=status):
                responses = [http_error(status) for _ in range(expected_attempts)]
                transport = Mock(side_effect=responses)
                client = OpenAICompatibleClient(LLMClientConfig(), transport=transport)
                with patch("openplaytest.core.llm_client.time.sleep"):
                    with self.assertRaises(LLMClientError):
                        client.chat_completion([])
                self.assertEqual(transport.call_count, expected_attempts)
                self.assertTrue(all(response.closed for response in responses))

    def test_api_key_env(self) -> None:
        transport = Mock(return_value=completion("ok"))
        cfg = LLMClientConfig(api_key_env="OPENAI_API_KEY")
        client = OpenAICompatibleClient(cfg, transport=transport)
        with patch.dict("os.environ", {"OPENAI_API_KEY": "env-key"}, clear=True):
            self.assertEqual(OpenAICompatibleClient(LLMClientConfig()).resolve_api_key(), "")
            self.assertEqual(client.resolve_api_key(), "env-key")
            client.chat_completion([])
            self.assertEqual(
                transport.call_args.args[0].get_header("Authorization"), "Bearer env-key"
            )
            cfg.api_key = "explicit-key"
            self.assertEqual(client.resolve_api_key(), "explicit-key")
        with patch.dict("os.environ", {}, clear=True):
            cfg.api_key = ""
            self.assertEqual(client.resolve_api_key(), "")

    def test_vlm_judge_uses_shared_client_and_keeps_deduplication(self) -> None:
        judge = VLMVisualJudge(VLMJudgeConfig(api_key="vision-key"))
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00", image_bytes=b"image")
        near = FrameSample(ts=11.0, width=1, height=1, phash="01", image_bytes=b"image")
        content = '{"glitches":[{"severity":"P2","title":" Broken UI ","detail":" Detail "}]}'
        with patch("openplaytest.core.llm_client.urlopen") as transport:
            transport.return_value = completion(f"```json\n{content}\n```")
            (finding,) = judge.judge_frame(frame, context_hint="Pause menu")
            self.assertEqual(judge.judge_frame(near), [])
        transport.assert_called_once()
        request = transport.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer vision-key")
        text, image = json.loads(request.data)["messages"][0]["content"]
        self.assertIn("Pause menu", text["text"])
        self.assertEqual(image["image_url"]["url"], "data:image/png;base64,aW1hZ2U=")
        self.assertEqual(finding.fingerprint, sha256(b"vlm_judge\0broken ui").hexdigest()[:16])
        self.assertEqual(finding.category, FindingCategory.VISUAL_GLITCH)
        self.assertEqual(finding.severity, Severity.P2)
        self.assertEqual(finding.title, "Broken UI")
        self.assertEqual(finding.sample_message, "Detail")
        self.assertEqual(finding.source, "vlm_judge")
        self.assertEqual((finding.first_seen_ts, finding.last_seen_ts), (10.0, 10.0))

    def test_vlm_judge_reports_network_error(self) -> None:
        judge = VLMVisualJudge(VLMJudgeConfig(base_url="http://127.0.0.1:11434/network/v1"))
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00", image_bytes=b"image")
        with patch("openplaytest.core.vlm_judge.urlopen", side_effect=OSError("offline")) as transport:
            self.assertEqual(judge.judge_frame(frame), [])
        transport.assert_called_once()
        self.assertEqual(judge.last_status, "unavailable")
        self.assertIn("offline", judge.last_error)

    def test_vlm_judge_reports_invalid_json(self) -> None:
        judge = VLMVisualJudge(VLMJudgeConfig())
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00", image_bytes=b"image")
        with patch(
            "openplaytest.core.vlm_judge.urlopen", return_value=completion("invalid JSON")
        ) as transport:
            self.assertEqual(judge.judge_frame(frame), [])
        transport.assert_called_once()
        self.assertEqual(judge.last_status, "unavailable")
        self.assertIn("No valid JSON object found", judge.last_error)

    def test_vlm_judge_retries_same_frame_after_failed_request(self) -> None:
        judge = VLMVisualJudge(VLMJudgeConfig(base_url="http://127.0.0.1:11434/recovery/v1"))
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00", image_bytes=b"image")
        content = '{"glitches":[{"severity":"P2","title":"Broken UI","detail":"Detail"}]}'
        with patch(
            "openplaytest.core.vlm_judge.urlopen",
            side_effect=[OSError("offline"), completion(content)],
        ) as transport:
            self.assertEqual(judge.judge_frame(frame), [])
            transport.assert_called_once()
            (finding,) = judge.judge_frame(frame)
            self.assertEqual(transport.call_count, 2)
            self.assertEqual(judge.judge_frame(frame), [])
            self.assertEqual(transport.call_count, 2)
        self.assertEqual(finding.title, "Broken UI")
        self.assertEqual(judge.last_status, "available")
        self.assertEqual(judge.last_error, "")
