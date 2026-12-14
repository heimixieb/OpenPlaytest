"""Scan release files for playtest hooks that should not ship."""

from __future__ import annotations

import io
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from openplaytest.core.path_safety import is_reparse_or_symlink

_FORBIDDEN_PATTERNS = (
    "OPENPLAYTEST_AGENT",
    "openplaytest_adapter",
    "ai_playtest_agent",
    "L2AdapterServer",
    "UOpenPlaytestAdapterSubsystem",
    "OpenPlaytestAdapter.h",
    "19731",
)
_TEXT_EXTENSIONS = {
    ".bat", ".c", ".cfg", ".cmake", ".conf", ".config", ".cpp", ".cs", ".css", ".csv",
    ".gd", ".gdextension", ".gdshader", ".go", ".h", ".hpp", ".html", ".ini", ".js",
    ".json", ".log", ".lua", ".manifest", ".md", ".properties", ".ps1", ".py", ".rs",
    ".sh", ".shader", ".svg", ".toml", ".ts", ".tscn", ".tres", ".tsv", ".txt",
    ".uplugin", ".uproject", ".xml", ".yaml", ".yml",
}
_TEXT_FILENAMES = {"dockerfile", "license", "makefile"}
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

    skipped_files: int = 0
    skipped_reasons: dict[str, int] = field(default_factory=dict)
    truncated: bool = False
    diagnostics: list[str] = field(default_factory=list)
    binary_scanned_files: int = 0

    @property
    def files_scanned(self) -> int:
        return self.scanned_files

    def to_dict(self) -> dict[str, Any]:
        payload = {**asdict(self), "files_scanned": self.files_scanned}
        if not self.binary_scanned_files:
            payload.pop("binary_scanned_files")
        return payload


def _text_encoding(handle: io.BufferedReader) -> str:
    prefix = handle.peek(3)
    for bom, encoding in (
        (b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"),
    ):
        if prefix.startswith(bom):
            handle.read(len(bom))
            return encoding
    return "utf-8"


def _raise_walk_error(error: OSError) -> None:
    raise error


def _raw_markers(path: Path) -> list[str]:
    """Scan bounded overlapping chunks. Do not include arbitrary binary bytes in reports."""
    markers = {
        name: tuple(name.lower().encode(enc) for enc in ("utf-8", "utf-16-le", "utf-16-be"))
        for name in _FORBIDDEN_PATTERNS
    }
    overlap = max(len(pattern) for group in markers.values() for pattern in group) - 1
    found = []
    tail = b""
    with path.open("rb") as stream:
        while chunk := stream.read(64 * 1024):
            data = tail + chunk.lower()
            for name, variants in markers.items():
                if name not in found and any(marker in data for marker in variants):
                    found.append(name)
            tail = data[-overlap:]
    return found


def scan_release_tree(
    root: str | Path,
    extra_patterns: list[str] | None = None,
    *,
    allow_empty: bool = False,
    binary_fallback: bool = False,
    max_line_bytes: int = 1024 * 1024,
    max_findings: int = 500,
) -> GuardrailReport:
    """Scan bounded text lines and fail if coverage is missing or incomplete."""
    if type(max_line_bytes) is not int or max_line_bytes < 1:
        raise ValueError("max_line_bytes must be a positive integer")
    if type(max_findings) is not int or max_findings < 1:
        raise ValueError("max_findings must be a positive integer")
    root_path = Path(root)
    if is_reparse_or_symlink(root_path) or not root_path.is_dir():
        raise ValueError(f"Release target must be a regular directory: {root_path}")
    pattern_names = dict.fromkeys((*_FORBIDDEN_PATTERNS, *(extra_patterns or ())))
    patterns = [
        (name, re.compile(r"\b19731\b" if name == "19731" else name, re.IGNORECASE))
        for name in pattern_names
    ]

    report = GuardrailReport(True, 0, [])

    def skip(reason: str) -> None:
        report.skipped_files += 1
        report.skipped_reasons[reason] = report.skipped_reasons.get(reason, 0) + 1

    def finish() -> GuardrailReport:
        if not report.files_scanned and not allow_empty:
            report.diagnostics.append(
                "No text files were scanned. Stage readable release artifacts or use --allow-empty."
            )
        report.ok = not (report.violations or report.diagnostics or report.truncated)
        return report

    for directory, subdirs, files in os.walk(root_path, onerror=_raise_walk_error):
        parent = Path(directory)
        subdirs[:] = sorted(
            name for name in subdirs
            if name not in _SKIPPED_DIRS and not is_reparse_or_symlink(parent / name)
        )
        for filename in sorted(files):
            path = parent / filename
            if filename in _SKIPPED_DIRS:
                skip("excluded")
                continue
            if is_reparse_or_symlink(path) or not path.is_file():
                skip("non_regular")
                continue
            relative_path = path.relative_to(root_path).as_posix()
            expected_text = (
                path.suffix.lower() in _TEXT_EXTENSIONS or filename.lower() in _TEXT_FILENAMES
            )
            reason = None
            before_file = len(report.violations)
            try:
                with path.open("rb") as raw:
                    encoding = _text_encoding(raw)
                    with io.TextIOWrapper(raw, encoding=encoding, newline="") as handle:
                        line_number = 0
                        while line := handle.readline(max_line_bytes + 3):
                            line_number += 1
                            line = line.rstrip("\r\n")
                            if _BINARY_CONTROL.search(line):
                                reason = "binary"
                                break
                            if len(line.encode(encoding)) > max_line_bytes:
                                reason = "line_too_long"
                                report.truncated = True
                                report.diagnostics.append(
                                    f"{relative_path}:{line_number} exceeds {max_line_bytes} bytes per line"
                                )
                                break
                            for name, pattern in patterns:
                                if match := pattern.search(line):
                                    if len(report.violations) == max_findings:
                                        report.scanned_files += 1
                                        report.truncated = True
                                        report.diagnostics.append(f"Stopped after {max_findings} findings")
                                        return finish()
                                    start = max(0, match.start() - 60)
                                    report.violations.append(
                                        GuardrailViolation(
                                            relative_path, line_number, name, line[start : start + 160].strip()
                                        )
                                    )
            except UnicodeDecodeError:
                reason = "decode_error"
            except OSError as exc:
                reason = "read_error"
                report.diagnostics.append(f"Could not read {relative_path}: {exc}")

            if reason is None:
                if line_number:
                    report.scanned_files += 1
                else:
                    skip("empty")
                continue
            if binary_fallback and expected_text and reason in ("binary", "decode_error"):
                if extra_patterns:
                    report.diagnostics.append(f"Cannot verify extra regular expressions in binary file: {relative_path}")
                try:
                    names = _raw_markers(path)
                except OSError as exc:
                    skip("read_error")
                    report.diagnostics.append(f"Could not read {relative_path}: {exc}")
                    continue
                report.scanned_files += 1
                report.binary_scanned_files += 1
                seen = {item.pattern for item in report.violations[before_file:]}
                for name in names:
                    if name in seen:
                        continue
                    if len(report.violations) >= max_findings:
                        report.truncated = True
                        report.diagnostics.append(f"Stopped after {max_findings} findings")
                        return finish()
                    report.violations.append(GuardrailViolation(relative_path, 0, name, "[binary marker]"))
                continue
            skip(reason)
            if expected_text and reason in ("binary", "decode_error"):
                report.diagnostics.append(
                    f"Expected text file could not be decoded: {relative_path} ({reason})"
                )
    return finish()
