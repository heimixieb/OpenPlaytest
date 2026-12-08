"""Scan release files for playtest hooks that should not ship."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_FORBIDDEN_PATTERNS = (
    "OPENPLAYTEST_AGENT",
    "openplaytest_adapter",
    "ai_playtest_agent",
    "L2AdapterServer",
    "UOpenPlaytestAdapterSubsystem",
    "OpenPlaytestAdapter.h",
    "19731",
)
_SKIPPED_DIRS = {".git", ".venv", "__pycache__"}
_BINARY_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1a\x1c-\x1f]")


@dataclass(slots=True)
class GuardrailViolation:
    path: str
    line: int
    pattern: str
    snippet: str


@dataclass(slots=True)
class GuardrailReport:
    ok: bool
    scanned_files: int
    violations: list[GuardrailViolation]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read_text(path: Path) -> str | None:
    data = path.read_bytes()
    encoding = "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    try:
        content = data.decode(encoding)
    except UnicodeDecodeError:
        return None
    return None if _BINARY_CONTROL.search(content) else content


def _raise_walk_error(error: OSError) -> None:
    raise error


def scan_release_tree(
    root: str | Path, extra_patterns: list[str] | None = None
) -> GuardrailReport:
    """Scan regular text files and apply any extra regular expressions line by line."""
    root_path = Path(root)
    pattern_names = dict.fromkeys((*_FORBIDDEN_PATTERNS, *(extra_patterns or ())))
    patterns = [
        (name, re.compile(r"\b19731\b" if name == "19731" else name, re.IGNORECASE))
        for name in pattern_names
    ]
    scanned_files = 0
    violations: list[GuardrailViolation] = []
    for directory, subdirs, files in os.walk(root_path, onerror=_raise_walk_error):
        subdirs[:] = sorted(name for name in subdirs if name not in _SKIPPED_DIRS)
        for filename in sorted(files):
            path = Path(directory) / filename
            if filename in _SKIPPED_DIRS or path.is_symlink() or not path.is_file():
                continue
            content = _read_text(path)
            if content is None:
                continue
            scanned_files += 1
            relative_path = path.relative_to(root_path).as_posix()
            for line_number, line in enumerate(content.splitlines(), start=1):
                for name, pattern in patterns:
                    if match := pattern.search(line):
                        start = max(0, match.start() - 60)
                        snippet = line[start : max(match.end(), start + 160)].strip()
                        violations.append(
                            GuardrailViolation(relative_path, line_number, name, snippet)
                        )
    return GuardrailReport(not violations, scanned_files, violations)
