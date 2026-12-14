"""A single disposable regex interpreter per patrol, with bounded batch time."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from typing import Any

_MAX_REGEX_CHARS = 1024
_MAX_TAIL_PATTERNS = 64
_REGEX_TIMEOUT_SEC = 1.0
_WORKER = r"""
import json
import re
import sys

for request in sys.stdin.buffer:
    groups, lines = json.loads(request)
    compiled = [[re.compile(pattern) for pattern in group] for group in groups]
    for index, line in enumerate(lines):
        flags = sum(1 << n for n, group in enumerate(compiled)
                    if any(pattern.search(line) for pattern in group))
        if flags:
            print(index, flags, flush=True)
    print("done", flush=True)
"""


def compile_patterns(patterns: Any) -> tuple[str, ...]:
    valid = []
    for index, pattern in enumerate(patterns):
        if index >= _MAX_TAIL_PATTERNS:
            break
        if not isinstance(pattern, str) or len(pattern) > _MAX_REGEX_CHARS:
            continue
        try:
            re.compile(pattern)
        except (ValueError, OverflowError, RecursionError, re.error):
            continue
        valid.append(pattern)
    return tuple(valid)


class LogMatcher:
    """Keep configured regexes outside the host. Never wait indefinitely on pipe I/O."""

    def __init__(self) -> None:
        self.process: subprocess.Popen[bytes] | None = None
        self.incomplete_batches = 0

    def close(self) -> None:
        proc, self.process = self.process, None
        if proc is not None:
            with proc:
                if proc.poll() is None:
                    proc.kill()

    def __del__(self) -> None:
        self.close()

    def match(
        self, lines: list[str], *groups: tuple[str, ...], timeout: float = _REGEX_TIMEOUT_SEC
    ) -> dict[int, int]:
        if not lines or not any(groups):
            return {}
        if self.process is None or self.process.poll() is not None:
            self.close()
            try:
                self.process = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-u", "-c", _WORKER],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
            except OSError:
                self.incomplete_batches += 1
                return {}
        proc = self.process
        results: dict[int, int] = {}
        finished = False
        payload = json.dumps((groups, lines)).encode("ascii") + b"\n"

        def exchange() -> None:
            nonlocal finished
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
                for reply in proc.stdout:
                    if reply.strip() == b"done":
                        finished = True
                        return
                    if reply.endswith(b"\n"):
                        index, flags = map(int, reply.split())
                        results[index] = flags
            except (ValueError, OSError):
                return

        io_thread = threading.Thread(target=exchange, daemon=True)
        io_thread.start()
        io_thread.join(min(timeout, _REGEX_TIMEOUT_SEC))
        if not finished:
            self.incomplete_batches += 1
            self.close()
            io_thread.join()
        return results
