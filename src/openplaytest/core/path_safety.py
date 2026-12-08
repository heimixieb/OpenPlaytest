"""Shared path sandboxing, image validation, loopback/URL guards, and CI output helpers."""

from __future__ import annotations

import ipaddress
import os
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_MAX_IMAGE_BYTES = 16 * 1024 * 1024  # 16 MiB
DEFAULT_MAX_TEXT_BYTES = 8 * 1024 * 1024  # 8 MiB

_ALLOWED_IMAGE_SUBTYPES = frozenset({"png", "jpeg", "webp", "gif"})


def is_reparse_or_symlink(path: Path) -> bool:
    """Return True if *path* is a symlink or Windows junction/reparse point."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        file_attrs = getattr(st, "st_file_attributes", 0)
        # FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
        if file_attrs & 0x0400:
            return True
    except OSError:
        return False
    return False


def has_symlink_between(target: Path, root: Path) -> bool:
    """Check whether *target* or any intermediate component below *root* is a symlink/junction."""
    root_abs = Path(os.path.abspath(root))
    target_abs = Path(os.path.abspath(target))
    # Check from target up to root_abs (inclusive of target, exclusive of root_abs unless root itself)
    cur = target_abs
    visited: set[Path] = set()
    while True:
        if cur in visited:
            return True
        visited.add(cur)
        if is_reparse_or_symlink(cur):
            return True
        if cur == root_abs or cur.parent == cur:
            break
        cur = cur.parent
    return False


def resolve_within_root(
    path: str | Path,
    root: str | Path,
    *,
    allow_missing: bool = False,
    reject_symlinks: bool = True,
) -> Path:
    """Resolve *path* relative to *root* and enforce containment inside *root*.

    Raises ValueError on traversal, symlink escape, or missing file (when allow_missing=False).
    """
    raw = str(path).strip()
    if not raw:
        raise ValueError("Empty path is not allowed.")
    if "\x00" in raw:
        raise ValueError("Null byte in path is not allowed.")

    root_path = Path(root)
    root_resolved = root_path.resolve(strict=False)
    candidate = Path(raw)
    if not candidate.is_absolute():
        joined = root_resolved / candidate
    else:
        joined = candidate

    if reject_symlinks and has_symlink_between(joined, root_resolved):
        raise ValueError(f"Symlink/reparse point rejected in path: {raw}")

    resolved = joined.resolve(strict=False)
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes allowed root ({root_resolved}): {raw}") from exc

    if reject_symlinks and is_reparse_or_symlink(resolved):
        raise ValueError(f"Symlink target rejected: {raw}")

    if not allow_missing and not resolved.exists():
        raise ValueError(f"Path does not exist: {raw}")

    return resolved


def detect_image_subtype(data: bytes) -> str | None:
    """Identify image MIME subtype strictly from file magic headers."""
    if len(data) < 8:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def safe_read_bytes(
    path: str | Path,
    *,
    root: str | Path | None = None,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    allow_external: bool = False,
    reject_symlinks: bool = True,
) -> tuple[bytes, Path]:
    """Read a regular file with optional root sandboxing, symlink rejection, and byte cap."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive.")

    if root is not None and not allow_external:
        resolved = resolve_within_root(path, root, allow_missing=False, reject_symlinks=reject_symlinks)
    else:
        candidate = Path(path)
        if reject_symlinks and is_reparse_or_symlink(candidate):
            raise ValueError(f"Symlink target rejected: {path}")
        resolved = candidate.resolve(strict=True)
        if reject_symlinks and is_reparse_or_symlink(resolved):
            raise ValueError(f"Symlink target rejected: {path}")

    if not resolved.is_file():
        raise ValueError(f"Not a regular file: {resolved}")

    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if reject_symlinks and hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds size limit ({st.st_size} > {max_bytes} bytes): {resolved.name}")
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while True:
                chunk = fh.read(min(65536, max_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"File exceeds size limit ({max_bytes} bytes): {resolved.name}")
                chunks.append(chunk)
    finally:
        os.close(fd)

    return b"".join(chunks), resolved


def safe_read_image_bytes(
    path: str | Path,
    *,
    root: str | Path | None = None,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    allow_external: bool = False,
    reject_symlinks: bool = True,
) -> tuple[bytes, str, Path]:
    """Read and validate an image file within *root*, verifying magic bytes and byte budget.

    Returns ``(image_bytes, mime_subtype, resolved_path)`` where ``mime_subtype`` is one of
    ``png``, ``jpeg``, ``webp``, ``gif``.
    """
    data, resolved = safe_read_bytes(
        path,
        root=root,
        max_bytes=max_bytes,
        allow_external=allow_external,
        reject_symlinks=reject_symlinks,
    )
    subtype = detect_image_subtype(data)
    if subtype not in _ALLOWED_IMAGE_SUBTYPES:
        raise ValueError(f"Unsupported or invalid image header for file: {resolved.name}")
    return data, subtype, resolved


def is_loopback_host(host: str) -> bool:
    """Return True if *host* strictly refers to a local loopback address."""
    cleaned = str(host or "").strip()
    if not cleaned:
        return False
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    lowered = cleaned.lower().rstrip(".")
    if lowered == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
        return ip.is_loopback
    except ValueError:
        return False


def validate_remote_url(
    url: str,
    *,
    allow_insecure_http: bool | None = None,
) -> str:
    """Validate an HTTP(S) endpoint URL, enforcing HTTPS for non-loopback hosts by default.

    Set ``allow_insecure_http=True`` or env ``OPENPLAYTEST_ALLOW_INSECURE_HTTP=1`` to opt in
    to plaintext HTTP on non-loopback hosts (e.g., private trusted LANs).
    """
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Endpoint URL must not be empty.")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {scheme!r}; only http and https are allowed.")
    host = parsed.hostname or ""
    if not host:
        raise ValueError(f"URL is missing a hostname: {cleaned!r}")
    if parsed.username or parsed.password:
        raise ValueError("Embedded credentials in URL are not allowed; use headers/env vars instead.")
    if allow_insecure_http is None:
        allow_insecure_http = os.environ.get("OPENPLAYTEST_ALLOW_INSECURE_HTTP", "").strip() == "1"
    if scheme == "http" and not is_loopback_host(host) and not allow_insecure_http:
        raise ValueError(
            f"Refusing plaintext HTTP to non-loopback host {host!r}. "
            "Use https:// or explicitly set OPENPLAYTEST_ALLOW_INSECURE_HTTP=1 / allow_insecure_http=True."
        )
    return cleaned


def format_github_output(entries: dict[str, Any]) -> str:
    """Safely serialize key-value entries for GitHub Actions GITHUB_OUTPUT.

    Rejects invalid keys and uses randomized heredoc delimiters if any value contains newlines.
    """
    lines: list[str] = []
    for raw_key, raw_val in entries.items():
        key = str(raw_key)
        if not key or any(ch in key for ch in ("\r", "\n", "=", "\x00")):
            raise ValueError(f"Invalid GITHUB_OUTPUT key: {key!r}")
        value = str(raw_val)
        if "\x00" in value:
            raise ValueError(f"Null byte not allowed in GITHUB_OUTPUT value for {key!r}")
        if "\n" in value or "\r" in value:
            delimiter = f"OPT_EOF_{secrets.token_hex(12)}"
            while delimiter in value:
                delimiter = f"OPT_EOF_{secrets.token_hex(12)}"
            lines.append(f"{key}<<{delimiter}\n{value}\n{delimiter}\n")
        else:
            lines.append(f"{key}={value}\n")
    return "".join(lines)
