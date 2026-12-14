"""Opt-in fingerprints of the actual artifacts about to run."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from openplaytest.config import RunnerConfig
from openplaytest.core.path_safety import is_reparse_or_symlink

_PRIVATE = re.compile(r"token|secret|password|credential|api.?key|private.?key|authorization", re.I)


def public_labels(values: Any) -> dict[str, str]:
    """Only publish explicitly supplied, flat, bounded labels. Never dump runner state."""
    if not isinstance(values, dict):
        return {}
    result = {}
    for key, value in values.items():
        if not isinstance(key, str) or _PRIVATE.search(key) or key.lower().startswith("sha256."):
            continue
        if type(value) not in (str, int, float, bool) or not key.strip() or len(key) > 96:
            continue
        result[key] = " ".join(str(value).split())[:512]
        if len(result) == 64:
            break
    return result


def _file_digest(path: Path) -> bytes:
    if is_reparse_or_symlink(path) or not path.is_file():
        raise ValueError(f"Build input must be a regular file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.digest()


def _raise(error: OSError) -> None:
    raise error


def build_digest(path: Path) -> str:
    """Hash files directly, or a deterministic manifest of directory-relative paths."""
    if is_reparse_or_symlink(path):
        raise ValueError(f"Build input must not be a link: {path}")
    if not path.is_dir():
        return _file_digest(path).hex()
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(path, onerror=_raise):
        dirs.sort()
        for directory in dirs:
            if is_reparse_or_symlink(Path(root) / directory):
                raise ValueError(f"Linked directory in build input: {directory}")
        for name in sorted(files):
            entry = Path(root) / name
            digest.update(entry.relative_to(path).as_posix().encode("utf-8") + b"\0")
            digest.update(_file_digest(entry))
    return digest.hexdigest()


def collect_build(cfg: RunnerConfig, meta: dict[str, str]) -> None:
    meta.update(public_labels(cfg.build_meta))
    for name, relative in cfg.build_files.items():
        actual = build_digest(Path(cfg.cwd) / relative)
        meta[f"sha256.{name}"] = actual
        expected = cfg.expected_sha256.get(name)
        if expected is not None and actual != expected.lower():
            raise ValueError(f"Build mismatch for {name}: expected {expected}, found {actual}")
