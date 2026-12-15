"""Bound the size of live batch checkpoints without changing finished manifests."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import suppress
from pathlib import Path

from openplaytest.core.path_safety import (
    DEFAULT_MAX_TEXT_BYTES,
    is_reparse_or_symlink,
    resolve_within_root,
    safe_read_bytes,
)
from openplaytest.core.report import _atomic_json, _atomic_text

SCHEMA = "openplaytest.batch/1"
_PAGED_SCHEMA = "openplaytest.batch/2"
_PAGE_SIZE = 32


class BatchStore:
    """Keep the mutable attempt in the manifest. Only seal immutable prefixes.

    The writer holds batch_lock. Each page contains the digest of its predecessor.
    Publishing pages before the header makes a crash safe on either side of a
    rollover. Readers follow the committed head only, never a directory listing.
    """

    def __init__(self, path: Path):
        self.path = path
        self._history = path.with_suffix(".history")
        self._pages: list[str] = []

    def _manifest(self) -> dict:
        if is_reparse_or_symlink(self.path):
            raise ValueError("Batch manifest must not be a link")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Malformed batch manifest")
        return data

    def read(self) -> dict:
        """Expand a live manifest to the same shape as a finalized batch."""
        data = self._manifest()
        self._pages.clear()
        if data.get("schema") != _PAGED_SCHEMA:
            if "history" in data or "history_count" in data:
                raise ValueError("Unexpected batch history")
            return data
        tail = data.get("attempts")
        count = data.get("history_count")
        if (
            not isinstance(tail, list)
            or not 1 <= len(tail) <= _PAGE_SIZE
            or type(count) is not int
            or count < _PAGE_SIZE
            or count % _PAGE_SIZE
            or data.get("status") == "PASS"
        ):
            raise ValueError("Invalid live batch manifest")
        try:
            pages = self._read_pages(data)
        except (OSError, ValueError):
            # A concurrent writer may have published the full snapshot and
            # retired the pages between our header read and the first page.
            latest = self._manifest()
            if (
                latest.get("schema") == SCHEMA
                and latest.get("batch_id") == data.get("batch_id")
                and "history" not in latest
                and "history_count" not in latest
            ):
                return latest
            raise
        rows = [row for _, chunk in reversed(pages) for row in chunk]
        rows.extend(tail)
        self._pages = [digest for digest, _ in reversed(pages)]
        del data["history"], data["history_count"]
        data.update(schema=SCHEMA, attempts=rows)
        return data

    def _read_pages(self, data: dict) -> list[tuple[str, list]]:
        digest = data.get("history")
        pages = []
        for _ in range(data["history_count"] // _PAGE_SIZE):
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Invalid batch history digest")
            raw, _ = safe_read_bytes(
                Path(self._history.name) / f"{digest}.json", root=self.path.parent
            )
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Batch history checksum mismatch")
            page = json.loads(raw)
            if (
                not isinstance(page, dict)
                or page.get("batch_id") != data.get("batch_id")
                or "previous" not in page
                or not isinstance(page.get("attempts"), list)
                or len(page["attempts"]) != _PAGE_SIZE
            ):
                raise ValueError("Invalid batch history page")
            pages.append((digest, page["attempts"]))
            digest = page["previous"]
        if digest is not None:
            raise ValueError("Inconsistent batch history length")
        return pages

    def checkpoint(self, batch: dict) -> None:
        rows = batch["attempts"]
        offset = len(self._pages) * _PAGE_SIZE
        while len(rows) - offset > _PAGE_SIZE:
            chunk = rows[offset : offset + _PAGE_SIZE]
            page = {
                "batch_id": batch["batch_id"],
                "previous": self._pages[-1] if self._pages else None,
                "attempts": chunk,
            }
            payload = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
            raw = payload.encode("utf-8")
            if len(raw) > DEFAULT_MAX_TEXT_BYTES:
                raise ValueError("Batch history page exceeds size limit")
            digest = hashlib.sha256(raw).hexdigest()
            directory = resolve_within_root(self._history.name, self.path.parent, allow_missing=True)
            directory.mkdir(exist_ok=True)
            _atomic_text(directory / f"{digest}.json", payload)
            self._pages.append(digest)
            offset += _PAGE_SIZE
        if self._pages:
            batch = dict(
                batch,
                schema=_PAGED_SCHEMA,
                history=self._pages[-1],
                history_count=offset,
                attempts=rows[offset:],
            )
        _atomic_json(self.path, batch)

    def finish(self, batch: dict) -> None:
        """Only retire known pages after the standalone manifest is committed."""
        _atomic_json(self.path, batch)
        if self._pages:
            with suppress(OSError, ValueError):
                directory = resolve_within_root(self._history.name, self.path.parent)
                for digest in self._pages:
                    with suppress(OSError):
                        (directory / f"{digest}.json").unlink(missing_ok=True)
                directory.rmdir()
            self._pages.clear()
