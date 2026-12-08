"""Optional visual glitch detection through an OpenAI-compatible endpoint."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from typing import Any
from urllib.request import Request

from openplaytest.core import llm_client
from openplaytest.types import Finding, FindingCategory, FrameSample, Severity


def urlopen(request: Request, *, timeout: float) -> Any:
    return llm_client.urlopen(request, timeout=timeout)


@dataclass(slots=True)
class VLMJudgeConfig:
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    timeout_sec: float = 20.0
    min_hamming_distance: int = 6
    allow_insecure_http: bool | None = None


class VLMVisualJudge:
    def __init__(self, cfg: VLMJudgeConfig) -> None:
        self.cfg = cfg
        self._recent_hashes: deque[int] = deque(maxlen=32)
        self.last_error = ""
        self.last_status = "pending"
        self._client = llm_client.OpenAICompatibleClient(
            llm_client.LLMClientConfig(
                base_url=self.cfg.base_url,
                model=self.cfg.model,
                api_key=self.cfg.api_key,
                timeout_sec=self.cfg.timeout_sec,
                max_retries=0,
                allow_insecure_http=self.cfg.allow_insecure_http,
            ),
            transport=lambda request, *, timeout: urlopen(request, timeout=timeout),
        )

    def judge_frame(self, frame: FrameSample, context_hint: str = "") -> list[Finding]:
        if frame.image_format.lower() != "png" or not frame.image_bytes:
            return []

        try:
            phash = int(frame.phash, 16)
        except ValueError:
            phash = None
        threshold = self.cfg.min_hamming_distance
        if phash is not None and threshold > 0 and any(
            (phash ^ previous).bit_count() < threshold for previous in self._recent_hashes
        ):
            return []

        prompt = (
            'Inspect this screenshot for visible rendering or UI glitches. Use P1 for a '
            'gameplay blocker and P2 for other visual glitches. Return only JSON in the '
            'form {"glitches": [{"severity": "P1", "title": "...", "detail": "..."}]}. '
            'Return an empty glitches array if there are no visible glitches.'
        )
        if context_hint:
            prompt += f"\nGame context: {context_hint}"
        try:
            result, _ = self._client.chat_json(prompt, images=[(frame.image_bytes, "png")])
        except (llm_client.LLMClientError, ValueError) as exc:
            self.last_status = "unavailable"
            self.last_error = str(exc)
            return []
        self.last_error = ""
        glitches = result.get("glitches")
        if not isinstance(glitches, list):
            self.last_status = "unavailable"
            self.last_error = "Visual judge reply is missing the glitches list"
            return []
        self.last_status = "available"
        if phash is not None:
            self._recent_hashes.append(phash)

        findings = []
        for glitch in glitches:
            if not isinstance(glitch, dict) or glitch.get("severity") not in ("P1", "P2"):
                continue
            title = glitch.get("title")
            detail = glitch.get("detail")
            if not isinstance(title, str) or not title.strip() or not isinstance(detail, str):
                continue
            title = title.strip()
            fingerprint = sha256(f"vlm_judge\0{title.casefold()}".encode("utf-8", "replace"))
            findings.append(
                Finding(
                    fingerprint=fingerprint.hexdigest()[:16],
                    severity=Severity(glitch["severity"]),
                    category=FindingCategory.VISUAL_GLITCH,
                    title=title,
                    source="vlm_judge",
                    first_seen_ts=frame.ts,
                    last_seen_ts=frame.ts,
                    sample_message=detail.strip(),
                )
            )
        return findings
