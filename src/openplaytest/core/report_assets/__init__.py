"""Bundled Observatory CSS, JavaScript, and SVG assets for single-file HTML reports."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files

LOGO_SVG = """<svg class="brand-icon" viewBox="0 0 32 32" fill="none" aria-hidden="true">
  <defs>
    <linearGradient id="opt-grad" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="100%" stop-color="#10b981"/>
    </linearGradient>
  </defs>
  <rect x="2" y="2" width="28" height="28" rx="8" fill="url(#opt-grad)" fill-opacity="0.14"
        stroke="url(#opt-grad)" stroke-width="1.75"/>
  <circle cx="16" cy="16" r="8.5" stroke="url(#opt-grad)" stroke-width="1.3" stroke-dasharray="3 2.5"/>
  <path d="M13.5 11.8L21 16L13.5 20.2V11.8Z" fill="url(#opt-grad)"/>
</svg>"""

SHIELD_OK_SVG = """<svg class="empty-icon" viewBox="0 0 48 48" fill="none" aria-hidden="true">
  <circle cx="24" cy="24" r="22" fill="var(--ok-soft)" stroke="var(--ok)" stroke-width="1.5"/>
  <path d="M16 24.5L21.5 30L33 18.5" stroke="var(--ok)" stroke-width="2.6"
        stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""

ASSET_FILES: tuple[str, ...] = (
    "observatory_tokens.css",
    "report.css",
    "report.js",
    "stress_report.css",
    "stress_report.js",
    "diff_report.css",
    "diff_report.js",
    "trend_report.css",
    "trend_report.js",
    "inspector_web.html",
    "recorder_web.html",
)


@lru_cache(maxsize=16)
def load_asset(name: str) -> str:
    """Load a bundled text asset from the report_assets package."""
    if name not in ASSET_FILES:
        raise ValueError(f"Unknown report asset: {name!r}")
    return files(__package__).joinpath(name).read_text(encoding="utf-8")


@lru_cache(maxsize=8)
def load_css(stylesheet: str) -> str:
    """Return shared Observatory tokens concatenated with a report stylesheet."""
    return f"{load_asset('observatory_tokens.css')}\n{load_asset(stylesheet)}"
