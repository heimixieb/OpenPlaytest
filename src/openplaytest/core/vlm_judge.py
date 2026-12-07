"""Optional visual glitch detection through an OpenAI-compatible endpoint."""

from __future__ import annotations

import base64
import http.client
import json
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from urllib.request import Request, urlopen

from openplaytest.types import Finding, FindingCategory, FrameSample, Severity


@dataclass(slots=True)
class VLMJudgeConfig:
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    timeout_sec: float = 20.0
    min_hamming_distance: int = 6


class VLMVisualJudge:
    def __init__(self, cfg: VLMJudgeConfig) -> None:
        self.cfg = cfg
        self._recent_hashes: deque[int] = deque(maxlen=32)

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
        image = base64.b64encode(frame.image_bytes).decode("ascii")
        payload = {
            "model": self.cfg.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image}"},
                        },
                    ],
                }
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.cfg.api_key:
            headers["Authorization"] = f"Bearer {self.cfg.api_key}"
        try:
            request = Request(
                f"{self.cfg.base_url.rstrip('/')}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urlopen(request, timeout=self.cfg.timeout_sec) as response:
                result = json.load(response)
            content = result["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                return []
            lines = content.strip().splitlines()
            if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
                content = "\n".join(lines[1:-1])
            glitches = json.loads(content)["glitches"]
        except (
            OSError, http.client.HTTPException, ValueError, TypeError, KeyError, IndexError,
            RecursionError,
        ):
            return []
        if not isinstance(glitches, list):
            return []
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
