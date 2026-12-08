"""Generate JSON, Markdown, and interactive HTML dashboard reports for OpenPlaytest."""

from __future__ import annotations

import base64
import json
import os
import re
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from openplaytest.config import ReportConfig
from openplaytest.types import Finding, PatrolResult, Severity, ensure_dir

_ERROR_LINE_RE = re.compile(
    r"(Traceback|AttributeError|Exception|FATAL|PANIC|\bERROR\b|rpc ignored|deadlock|save failed)",
    re.IGNORECASE,
)

_LOGO_SVG = """<svg class="brand-icon" viewBox="0 0 32 32" fill="none" aria-hidden="true">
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

_SHIELD_OK_SVG = """<svg class="empty-icon" viewBox="0 0 48 48" fill="none" aria-hidden="true">
  <circle cx="24" cy="24" r="22" fill="var(--ok-soft)" stroke="var(--ok)" stroke-width="1.5"/>
  <path d="M16 24.5L21.5 30L33 18.5" stroke="var(--ok)" stroke-width="2.6"
        stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""

_CSS = """
:root {
  --font-sans: "Inter", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", "Fira Code", ui-monospace, SFMono-Regular, monospace;

  /* Dark Observatory Theme (Default) */
  --bg: #0b0e14;
  --bg-elevated: #111622;
  --bg-card: #141a27;
  --bg-inset: #0d111a;
  --bg-hover: #1a2233;
  --border: #232d42;
  --border-strong: #32405c;
  --ink: #ecf2fc;
  --ink-secondary: #9fb0cc;
  --ink-muted: #6f82a3;

  --accent: #38bdf8;
  --accent-soft: rgba(56, 189, 248, 0.14);
  --ok: #10b981;
  --ok-soft: rgba(16, 185, 129, 0.14);
  --p0: #f43f5e;
  --p0-soft: rgba(244, 63, 94, 0.15);
  --p1: #f59e0b;
  --p1-soft: rgba(245, 158, 11, 0.15);
  --p2: #60a5fa;
  --p2-soft: rgba(96, 165, 250, 0.15);
  --info: #94a3b8;
  --info-soft: rgba(148, 163, 184, 0.14);

  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35);
  --shadow-md: 0 10px 30px rgba(0, 0, 0, 0.42);
  --glass: rgba(11, 14, 20, 0.82);
  color-scheme: dark;
}

:root[data-theme="light"] {
  --bg: #f4f7fb;
  --bg-elevated: #ffffff;
  --bg-card: #ffffff;
  --bg-inset: #f8fafd;
  --bg-hover: #eef3fa;
  --border: #dde5f0;
  --border-strong: #c4d1e3;
  --ink: #0f172a;
  --ink-secondary: #475569;
  --ink-muted: #64748b;

  --accent: #0284c7;
  --accent-soft: rgba(2, 132, 199, 0.10);
  --ok: #059669;
  --ok-soft: rgba(5, 150, 105, 0.11);
  --p0: #e11d48;
  --p0-soft: rgba(225, 29, 72, 0.10);
  --p1: #d97706;
  --p1-soft: rgba(217, 119, 6, 0.12);
  --p2: #2563eb;
  --p2-soft: rgba(37, 99, 235, 0.10);
  --info: #64748b;
  --info-soft: rgba(100, 116, 139, 0.11);

  --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06);
  --shadow-md: 0 12px 32px rgba(15, 23, 42, 0.10);
  --glass: rgba(244, 247, 251, 0.86);
  color-scheme: light;
}

*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.55;
  background: var(--bg);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
}
h1, h2, h3, h4, p { margin: 0; }
code, pre, .mono { font-family: var(--font-mono); }
.num { font-variant-numeric: tabular-nums; }

/* Sticky Command Bar */
.topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--glass);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--border);
}
.topbar-inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0.72rem clamp(1rem, 3vw, 2rem);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
}
.brand {
  display: flex;
  align-items: center;
  gap: 0.65rem;
}
.brand-icon { width: 30px; height: 30px; flex-shrink: 0; }
.brand-title {
  font-size: 1.02rem;
  font-weight: 700;
  letter-spacing: -0.02em;
}
.brand-sub {
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 0.16rem 0.5rem;
  border-radius: 999px;
  letter-spacing: 0.01em;
}
.topbar-actions {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
.verdict-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.76rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  padding: 0.28rem 0.72rem;
  border-radius: 999px;
}
.verdict-pill.pass { color: var(--ok); background: var(--ok-soft); border: 1px solid var(--ok); }
.verdict-pill.fail { color: var(--p0); background: var(--p0-soft); border: 1px solid var(--p0); }
.verdict-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-family: inherit;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--ink);
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.55rem;
  padding: 0.36rem 0.72rem;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, transform 0.1s ease;
}
.btn:hover { background: var(--bg-hover); border-color: var(--border-strong); }
.btn:active { transform: translateY(1px); }
.btn:focus-visible, input:focus-visible, summary:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.btn svg { width: 14px; height: 14px; }

/* Main Container */
.container {
  max-width: 1280px;
  margin: 0 auto;
  padding: 1.5rem clamp(1rem, 3vw, 2rem) 3.5rem;
}

/* Run Hero Metadata */
.hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
  margin-bottom: 1.25rem;
}
.hero h1 {
  font-size: clamp(1.45rem, 2.8vw, 2rem);
  font-weight: 750;
  letter-spacing: -0.03em;
  line-height: 1.2;
}
.meta-pills {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex-wrap: wrap;
  margin-top: 0.55rem;
}
.meta-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.76rem;
  color: var(--ink-secondary);
  background: var(--bg-card);
  border: 1px solid var(--border);
  padding: 0.22rem 0.6rem;
  border-radius: 0.45rem;
}
.meta-pill strong { color: var(--ink); font-weight: 600; }

/* KPI Bento Grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.85rem;
  margin-bottom: 1.25rem;
}
.kpi-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.85rem;
  padding: 1rem 1.15rem;
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  min-width: 0;
}
.kpi-label {
  font-size: 0.75rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
}
.kpi-value-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.kpi-value {
  font-size: 1.55rem;
  font-weight: 750;
  letter-spacing: -0.03em;
  line-height: 1.15;
}
.kpi-sub {
  font-size: 0.78rem;
  color: var(--ink-secondary);
}
.progress-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  overflow: hidden;
  display: flex;
}
.progress-pass { background: var(--ok); height: 100%; }
.progress-fail { background: var(--p0); height: 100%; }
.sev-row {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.sev-chip {
  font-size: 0.72rem;
  font-weight: 700;
  padding: 0.12rem 0.46rem;
  border-radius: 0.35rem;
}
.sev-chip.p0 { color: var(--p0); background: var(--p0-soft); }
.sev-chip.p1 { color: var(--p1); background: var(--p1-soft); }
.sev-chip.p2 { color: var(--p2); background: var(--p2-soft); }
.sev-chip.info { color: var(--info); background: var(--info-soft); }
.sev-chip.ok { color: var(--ok); background: var(--ok-soft); }

/* Analytics Grid (Charts + Steps) */
.analytics-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, 1fr);
  gap: 0.9rem;
  margin-bottom: 1.65rem;
}
.panel {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.85rem;
  padding: 1.05rem 1.2rem;
  box-shadow: var(--shadow-sm);
  min-width: 0;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.85rem;
}
.panel-title {
  font-size: 0.94rem;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.panel-meta {
  font-size: 0.76rem;
  color: var(--ink-muted);
}

/* SVG Charts */
.charts-stack { display: grid; gap: 0.85rem; }
.chart-box {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.65rem;
  padding: 0.7rem 0.85rem 0.55rem;
}
.chart-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 0.75rem;
  margin-bottom: 0.35rem;
}
.chart-title { font-weight: 650; color: var(--ink-secondary); }
.chart-stats { color: var(--ink-muted); }
.chart-svg { width: 100%; height: 112px; display: block; overflow: visible; }
.chart-empty {
  padding: 1.25rem;
  text-align: center;
  color: var(--ink-muted);
  font-size: 0.82rem;
}

/* Step Execution Trace */
.steps-list {
  display: grid;
  gap: 0.42rem;
  max-height: 344px;
  overflow-y: auto;
  padding-right: 0.25rem;
}
.step-row {
  display: grid;
  grid-template-columns: 24px minmax(110px, 1.15fr) minmax(70px, 1fr) 56px;
  align-items: center;
  gap: 0.6rem;
  padding: 0.48rem 0.6rem;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.55rem;
  font-size: 0.8rem;
}
.step-idx {
  font-size: 0.72rem;
  color: var(--ink-muted);
  text-align: right;
}
.step-name-wrap { min-width: 0; }
.step-name {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.step-detail {
  font-size: 0.72rem;
  color: var(--ink-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.dot.pass { background: var(--ok); }
.dot.fail { background: var(--p0); }
.bar-track {
  height: 8px;
  border-radius: 999px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  overflow: hidden;
}
.bar-fill {
  height: 100%;
  border-radius: 999px;
  min-width: 4px;
}
.bar-fill.pass { background: linear-gradient(90deg, var(--accent), var(--ok)); }
.bar-fill.fail { background: var(--p0); }
.step-time {
  text-align: right;
  font-size: 0.76rem;
  color: var(--ink-secondary);
}

/* Bug Triage Workbench */
.workbench-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 0.85rem;
}
.workbench-title-group {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.workbench-title-group h2 {
  font-size: 1.12rem;
  font-weight: 750;
  letter-spacing: -0.02em;
}
.count-pill {
  font-size: 0.75rem;
  font-weight: 700;
  padding: 0.14rem 0.55rem;
  border-radius: 999px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  color: var(--ink-secondary);
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.65rem;
  flex-wrap: wrap;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.8rem;
  padding: 0.65rem 0.85rem;
  margin-bottom: 0.85rem;
  box-shadow: var(--shadow-sm);
}
.search-wrap {
  position: relative;
  flex: 1 1 240px;
  min-width: 200px;
}
.search-wrap svg {
  position: absolute;
  left: 0.65rem;
  top: 50%;
  transform: translateY(-50%);
  width: 15px;
  height: 15px;
  color: var(--ink-muted);
  pointer-events: none;
}
.search-input {
  width: 100%;
  font-family: inherit;
  font-size: 0.82rem;
  color: var(--ink);
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 0.42rem 0.75rem 0.42rem 2.1rem;
}
.search-input::placeholder { color: var(--ink-muted); }
.filter-group {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  flex-wrap: wrap;
}
.pill-btn {
  font-family: inherit;
  font-size: 0.75rem;
  font-weight: 650;
  color: var(--ink-secondary);
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  padding: 0.3rem 0.62rem;
  cursor: pointer;
  transition: all 0.14s ease;
}
.pill-btn:hover { color: var(--ink); border-color: var(--border-strong); }
.pill-btn[aria-pressed="true"] {
  color: #ffffff;
  background: var(--accent);
  border-color: var(--accent);
}
.pill-btn[data-sev="P0"][aria-pressed="true"] { background: var(--p0); border-color: var(--p0); }
.pill-btn[data-sev="P1"][aria-pressed="true"] { background: var(--p1); border-color: var(--p1); color: #0b0e14; }
.pill-btn[data-sev="P2"][aria-pressed="true"] { background: var(--p2); border-color: var(--p2); }
.cat-select {
  font-family: inherit;
  font-size: 0.76rem;
  font-weight: 600;
  color: var(--ink);
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  padding: 0.32rem 0.6rem;
  cursor: pointer;
}

/* Finding Cards */
.finding-list { display: grid; gap: 0.7rem; }
details.finding {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-left-width: 4px;
  border-radius: 0.8rem;
  box-shadow: var(--shadow-sm);
  overflow: hidden;
}
details.finding[data-severity="P0"] { border-left-color: var(--p0); }
details.finding[data-severity="P1"] { border-left-color: var(--p1); }
details.finding[data-severity="P2"] { border-left-color: var(--p2); }
details.finding[data-severity="INFO"] { border-left-color: var(--info); }
details.finding > summary {
  list-style: none;
  cursor: pointer;
  padding: 0.85rem 1.05rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  transition: background 0.14s ease;
}
details.finding > summary::-webkit-details-marker { display: none; }
details.finding > summary:hover { background: var(--bg-hover); }
.finding-sum-left {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
  min-width: 0;
}
.chevron {
  width: 15px;
  height: 15px;
  color: var(--ink-muted);
  transition: transform 0.18s ease;
  flex-shrink: 0;
}
details.finding[open] > summary .chevron { transform: rotate(90deg); }
.finding-title { font-weight: 700; font-size: 0.92rem; }
.tag {
  font-size: 0.71rem;
  font-weight: 600;
  color: var(--ink-secondary);
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.35rem;
  padding: 0.1rem 0.45rem;
}
.finding-sum-right {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.75rem;
  color: var(--ink-muted);
}
.finding-body {
  padding: 0.25rem 1.1rem 1.1rem;
  border-top: 1px solid var(--border);
  display: grid;
  gap: 0.9rem;
}
.diag-callout {
  margin-top: 0.65rem;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.55rem;
  padding: 0.72rem 0.9rem;
  font-size: 0.82rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* Evidence + Thumbnail */
.evidence-row {
  display: flex;
  align-items: flex-start;
  gap: 1rem;
  flex-wrap: wrap;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.65rem;
  padding: 0.75rem;
}
.thumb-btn {
  position: relative;
  border: 1px solid var(--border-strong);
  border-radius: 0.5rem;
  overflow: hidden;
  padding: 0;
  background: #000;
  cursor: zoom-in;
  flex-shrink: 0;
}
.thumb-btn img {
  display: block;
  width: 220px;
  height: 124px;
  object-fit: cover;
}
.thumb-cap {
  position: absolute;
  inset: auto 0 0 0;
  background: rgba(0, 0, 0, 0.7);
  color: #f8fafc;
  font-size: 0.68rem;
  font-weight: 600;
  padding: 0.2rem 0.45rem;
  text-align: center;
}
.dashcam-video-wrap {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  flex-shrink: 0;
}
.dashcam-video {
  display: block;
  width: 220px;
  max-width: 100%;
  height: 124px;
  background: #000;
  border: 1px solid var(--border-strong);
  border-radius: 0.5rem;
  object-fit: cover;
}
.dashcam-video-cap {
  font-size: 0.69rem;
  color: var(--ink-muted);
  font-weight: 600;
}
.artifact-links {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  min-width: 180px;
}
.artifact-links-row { display: flex; gap: 0.45rem; flex-wrap: wrap; }
.artifact-link {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.76rem;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 0.28rem 0.62rem;
  border-radius: 0.45rem;
  text-decoration: none;
}
.artifact-link:hover { text-decoration: underline; }

/* Dual-Side Log Columns */
.logs-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}
.log-box {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.6rem;
  overflow: hidden;
  min-width: 0;
}
.log-box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.42rem 0.75rem;
  background: var(--bg-elevated);
  border-bottom: 1px solid var(--border);
  font-size: 0.74rem;
  font-weight: 700;
  color: var(--ink-secondary);
}
.log-lines {
  padding: 0.55rem 0.7rem;
  font-size: 0.75rem;
  line-height: 1.5;
  max-height: 220px;
  overflow: auto;
}
.log-line {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 0.08rem 0.3rem;
  border-radius: 0.25rem;
}
.log-line.err {
  background: var(--p0-soft);
  color: var(--p0);
  font-weight: 600;
}
.log-empty { color: var(--ink-muted); font-style: italic; }

/* Repro Action Timeline */
.repro-box {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.6rem;
  padding: 0.7rem 0.85rem;
}
.repro-title {
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--ink-secondary);
  margin-bottom: 0.5rem;
}
.repro-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.repro-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.32rem;
  font-size: 0.73rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.42rem;
  padding: 0.22rem 0.5rem;
}
.repro-ts { color: var(--ink-muted); }
.repro-op { font-weight: 650; color: var(--accent); }
.raw-json-toggle {
  margin-top: 0.55rem;
  font-size: 0.74rem;
  color: var(--ink-muted);
}
.raw-json-toggle summary { cursor: pointer; }
.raw-json-toggle pre {
  margin: 0.4rem 0 0;
  padding: 0.65rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  max-height: 220px;
  overflow: auto;
  font-size: 0.72rem;
}

/* Empty State */
.empty-state {
  background: var(--bg-card);
  border: 1px dashed var(--border-strong);
  border-radius: 0.9rem;
  padding: 2.5rem 1.5rem;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.65rem;
}
.empty-icon { width: 48px; height: 48px; }
.empty-state h3 { font-size: 1.05rem; font-weight: 700; }
.empty-state p { color: var(--ink-secondary); max-width: 460px; font-size: 0.85rem; }

/* Lightbox Modal */
.lightbox {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(5, 8, 15, 0.85);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1.5rem;
}
.lightbox[hidden] { display: none; }
.lightbox-inner {
  max-width: min(92vw, 1100px);
  max-height: 90vh;
  background: var(--bg-card);
  border: 1px solid var(--border-strong);
  border-radius: 0.9rem;
  padding: 0.85rem;
  box-shadow: var(--shadow-md);
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}
.lightbox-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  font-size: 0.8rem;
  color: var(--ink-secondary);
}
.lightbox-inner img {
  max-width: 100%;
  max-height: 76vh;
  border-radius: 0.5rem;
  object-fit: contain;
  background: #000;
}

.footer {
  margin-top: 2.5rem;
  padding-top: 1rem;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  font-size: 0.76rem;
  color: var(--ink-muted);
}

@media (max-width: 980px) {
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .analytics-grid { grid-template-columns: 1fr; }
  .logs-grid { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .kpi-grid { grid-template-columns: 1fr; }
  .step-row { grid-template-columns: 22px 1fr 56px; }
  .bar-track { display: none; }
}
"""

_JS = """
(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme-toggle");
  const themeLabel = document.getElementById("theme-label");
  const langBtn = document.getElementById("lang-toggle");
  const copyBtn = document.getElementById("copy-summary");
  const toggleAllBtn = document.getElementById("toggle-all");

  let currentLang = "en";
  let allExpanded = false;
  let copySuccessActive = false;

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(window.location.search).get("lang");
      if (q === "zh" || q === "zh-CN") return "zh";
      if (q === "en") return "en";
    } catch (_) {}
    try {
      const saved = localStorage.getItem("openplaytest-lang");
      if (saved === "zh" || saved === "en") return saved;
    } catch (_) {}
    return "en";
  }

  function syncDynamicLabels() {
    const theme = root.getAttribute("data-theme") || "dark";
    if (themeLabel) {
      themeLabel.textContent = currentLang === "zh"
        ? (theme === "light" ? "深色" : "浅色")
        : (theme === "light" ? "Dark" : "Light");
    }
    if (langBtn) {
      langBtn.textContent = currentLang === "zh" ? "EN" : "中文";
      langBtn.setAttribute(
        "aria-label",
        currentLang === "zh" ? "Switch to English" : "切换为简体中文"
      );
    }
    if (copyBtn && !copySuccessActive) {
      copyBtn.textContent = currentLang === "zh" ? "复制摘要" : "Copy Summary";
    }
    if (toggleAllBtn) {
      toggleAllBtn.textContent = currentLang === "zh"
        ? (allExpanded ? "全部收起" : "全部展开")
        : (allExpanded ? "Collapse All" : "Expand All");
    }
  }

  function applyLang(lang, persist) {
    currentLang = lang === "zh" ? "zh" : "en";
    root.lang = currentLang === "zh" ? "zh-CN" : "en";
    document.querySelectorAll("[data-zh]").forEach((el) => {
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = currentLang === "zh" ? el.dataset.zh : el.dataset.en;
    });
    document.querySelectorAll("[data-zh-placeholder]").forEach((el) => {
      if (el.dataset.enPlaceholder === undefined) el.dataset.enPlaceholder = el.placeholder || "";
      el.placeholder = currentLang === "zh" ? el.dataset.zhPlaceholder : el.dataset.enPlaceholder;
    });
    if (persist) {
      try { localStorage.setItem("openplaytest-lang", currentLang); } catch (_) {}
    }
    syncDynamicLabels();
  }

  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    try { localStorage.setItem("openplaytest-theme", theme); } catch (_) {}
    syncDynamicLabels();
  }
  try {
    const saved = localStorage.getItem("openplaytest-theme");
    if (saved === "light" || saved === "dark") applyTheme(saved);
  } catch (_) {}
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      applyTheme(next);
    });
  }
  if (langBtn) {
    langBtn.addEventListener("click", () => {
      applyLang(currentLang === "zh" ? "en" : "zh", true);
    });
  }

  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const b64 = copyBtn.dataset.summaryB64 || "";
      try {
        const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
        const text = new TextDecoder("utf-8").decode(bytes);
        await navigator.clipboard.writeText(text);
        copySuccessActive = true;
        copyBtn.textContent = currentLang === "zh" ? "已复制 ✓" : "Copied ✓";
        setTimeout(() => {
          copySuccessActive = false;
          syncDynamicLabels();
        }, 1600);
      } catch (_) {}
    });
  }

  const cards = Array.from(document.querySelectorAll("details.finding"));
  const sevButtons = Array.from(document.querySelectorAll("button[data-sev]"));
  const catSelect = document.getElementById("cat-filter");
  const searchInput = document.getElementById("finding-search");
  const visibleCount = document.getElementById("visible-count");
  const filterEmpty = document.getElementById("filter-empty");
  const resetBtn = document.getElementById("reset-filters");

  let activeSev = "ALL";

  function applyFilters() {
    const q = (searchInput ? searchInput.value : "").trim().toLowerCase();
    const cat = catSelect ? catSelect.value : "ALL";
    let shown = 0;
    cards.forEach((card) => {
      const sevOk = activeSev === "ALL" || card.dataset.severity === activeSev;
      const catOk = cat === "ALL" || card.dataset.category === cat;
      const hay = (card.dataset.search || "").toLowerCase();
      const qOk = !q || hay.includes(q);
      const visible = sevOk && catOk && qOk;
      card.hidden = !visible;
      if (visible) shown += 1;
    });
    if (visibleCount) visibleCount.textContent = shown + " / " + cards.length;
    if (filterEmpty) filterEmpty.hidden = cards.length === 0 || shown > 0;
  }

  sevButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      activeSev = btn.dataset.sev || "ALL";
      sevButtons.forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      applyFilters();
    });
  });
  if (catSelect) catSelect.addEventListener("change", applyFilters);
  if (searchInput) searchInput.addEventListener("input", applyFilters);
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      activeSev = "ALL";
      sevButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.sev === "ALL")));
      if (catSelect) catSelect.value = "ALL";
      if (searchInput) searchInput.value = "";
      applyFilters();
    });
  }
  if (toggleAllBtn) {
    toggleAllBtn.addEventListener("click", () => {
      allExpanded = !allExpanded;
      cards.forEach((c) => { if (!c.hidden) c.open = allExpanded; });
      syncDynamicLabels();
    });
  }

  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbTitle = document.getElementById("lightbox-title");
  const lbClose = document.getElementById("lightbox-close");

  function closeLightbox() {
    if (lightbox) lightbox.hidden = true;
    if (lbImg) lbImg.removeAttribute("src");
  }
  document.addEventListener("click", (ev) => {
    const thumb = ev.target.closest("button[data-lightbox-src]");
    if (thumb && lightbox && lbImg) {
      lbImg.src = thumb.dataset.lightboxSrc || "";
      if (lbTitle) {
        lbTitle.textContent = thumb.dataset.lightboxTitle || (currentLang === "zh" ? "捕获帧预览" : "Captured Frame");
      }
      lightbox.hidden = false;
    } else if (ev.target === lightbox) {
      closeLightbox();
    }
  });
  if (lbClose) lbClose.addEventListener("click", closeLightbox);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeLightbox();
  });

  applyLang(detectInitialLang(), false);
})();
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _artifact_href(value: str, output: Path) -> str:
    path = Path(value)
    if not path.is_absolute():
        candidate = path.absolute()
        path = candidate if candidate.is_relative_to(output) else output / path
    try:
        relative = Path(os.path.relpath(path, output)).as_posix()
    except ValueError:
        return path.as_uri()
    return quote(relative, safe="/")


def _render_svg_series_chart(
    series: list[dict[str, Any]],
    value_key: str,
    title: str,
    unit: str,
    stroke_color: str,
    gradient_id: str,
    threshold: float | None = None,
    threshold_mode: str = "below",
    threshold_label: str = "",
    threshold_label_zh: str = "",
    title_zh: str = "",
) -> str:
    zh_attr = f' data-zh="{escape(title_zh, quote=True)}"' if title_zh else ""
    if not series:
        return (
            f'<div class="chart-box">'
            f'<div class="chart-header"><span class="chart-title"{zh_attr}>{escape(title)}</span>'
            f'<span class="chart-stats" data-zh="无采样">No samples</span></div>'
            f'<div class="chart-empty" data-zh="本次运行未记录时序采样数据。">'
            f"No time-series samples recorded in this run.</div>"
            f"</div>"
        )

    points = [
        (float(item.get("t", idx)), float(item[value_key]))
        for idx, item in enumerate(series)
        if value_key in item and item[value_key] is not None
    ]
    if not points:
        return ""

    vals = [v for _, v in points]
    v_min = min(vals)
    v_max = max(vals)
    v_avg = sum(vals) / len(vals)
    low = min(v_min, threshold) if threshold is not None else v_min
    high = max(v_max, threshold) if threshold is not None else v_max
    if high - low < 1e-6:
        low = max(0.0, low - 10.0)
        high = high + 10.0
    pad = (high - low) * 0.14
    y_lo = max(0.0, low - pad)
    y_hi = high + pad

    t_lo = points[0][0]
    t_hi = points[-1][0]
    t_span = max(t_hi - t_lo, 0.001)

    w, h = 480.0, 110.0
    left, right, top, bottom = 42.0, 10.0, 10.0, 18.0
    plot_w = w - left - right
    plot_h = h - top - bottom

    def sx(t: float) -> float:
        if len(points) == 1:
            return left + plot_w * 0.5
        return left + ((t - t_lo) / t_span) * plot_w

    def sy(v: float) -> float:
        ratio = (v - y_lo) / max(y_hi - y_lo, 1e-6)
        return top + plot_h * (1.0 - ratio)

    coords = [(sx(t), sy(v), v) for t, v in points]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in coords)
    base_y = top + plot_h
    area = f"{coords[0][0]:.1f},{base_y:.1f} {poly} {coords[-1][0]:.1f},{base_y:.1f}"

    grid_lines = []
    for frac in (0.0, 0.5, 1.0):
        gy = top + plot_h * frac
        gv = y_hi - (y_hi - y_lo) * frac
        grid_lines.append(
            f'<line x1="{left:.1f}" y1="{gy:.1f}" x2="{w - right:.1f}" y2="{gy:.1f}" '
            f'stroke="var(--border)" stroke-width="1" stroke-dasharray="3 3"/>'
            f'<text x="{left - 6:.1f}" y="{gy + 3.5:.1f}" text-anchor="end" '
            f'fill="var(--ink-muted)" font-size="9.5" class="mono num">{gv:.0f}</text>'
        )

    thresh_svg = ""
    if threshold is not None and y_lo <= threshold <= y_hi:
        ty = sy(threshold)
        label_y = ty - 5.5 if ty > top + 14 else ty + 11.5
        t_zh_attr = (
            f' data-zh="{escape(threshold_label_zh, quote=True)}"' if threshold_label_zh else ""
        )
        thresh_svg = (
            f'<line x1="{left:.1f}" y1="{ty:.1f}" x2="{w - right:.1f}" y2="{ty:.1f}" '
            f'stroke="var(--p1)" stroke-width="1.2" stroke-dasharray="5 3"/>'
            f'<text x="{left + 4:.1f}" y="{label_y:.1f}" text-anchor="start" '
            f'fill="var(--p1)" font-size="9.2" font-weight="700" '
            f'style="paint-order:stroke;stroke:var(--bg-inset);stroke-width:3.5px;'
            f'stroke-linejoin:round"{t_zh_attr}>{escape(threshold_label)}</text>'
        )

    dots = []
    for x, y, v in coords:
        anomalous = False
        if threshold is not None:
            anomalous = (v < threshold) if threshold_mode == "below" else (v >= threshold)
        if anomalous:
            dots.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.6" fill="var(--p0)" '
                f'stroke="var(--bg-card)" stroke-width="1.5">'
                f"<title>{v:.1f} {escape(unit)}</title></circle>"
            )
    if coords:
        lx, ly, lv = coords[-1]
        dots.append(
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.2" fill="{stroke_color}" '
            f'stroke="var(--bg-card)" stroke-width="1.4">'
            f"<title>Latest: {lv:.1f} {escape(unit)}</title></circle>"
        )

    stats = f"min {v_min:.1f} · avg {v_avg:.1f} · max {v_max:.1f} {escape(unit)}"
    stats_zh = f"最低 {v_min:.1f} · 均值 {v_avg:.1f} · 最高 {v_max:.1f} {escape(unit)}"
    return (
        f'<div class="chart-box">'
        f'<div class="chart-header">'
        f'<span class="chart-title"{zh_attr}>{escape(title)}</span>'
        f'<span class="chart-stats mono num" data-zh="{escape(stats_zh, quote=True)}">{stats}</span>'
        f"</div>"
        f'<svg class="chart-svg" viewBox="0 0 {w:.0f} {h:.0f}" preserveAspectRatio="none" role="img" '
        f'aria-label="{escape(title)}">'
        f"<defs><linearGradient id=\"{gradient_id}\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\">"
        f'<stop offset="0%" stop-color="{stroke_color}" stop-opacity="0.28"/>'
        f'<stop offset="100%" stop-color="{stroke_color}" stop-opacity="0.01"/>'
        f"</linearGradient></defs>"
        f"{''.join(grid_lines)}"
        f"{thresh_svg}"
        f'<polygon points="{area}" fill="url(#{gradient_id})"/>'
        f'<polyline points="{poly}" fill="none" stroke="{stroke_color}" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        f"{''.join(dots)}"
        f'<text x="{left:.1f}" y="{h - 2:.1f}" fill="var(--ink-muted)" font-size="9" class="mono">'
        f"+{t_lo:.1f}s</text>"
        f'<text x="{w - right:.1f}" y="{h - 2:.1f}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="9" class="mono">+{t_hi:.1f}s</text>'
        f"</svg></div>"
    )


def _format_repro_timeline(actions: list[dict[str, Any]], started_ts: float) -> str:
    if not actions:
        return ""

    # Collapse consecutive identical move_keys_tick items so timeline stays scannable
    compact: list[tuple[float, str, str, int]] = []
    for item in actions:
        ts = float(item.get("ts", started_ts))
        rel = max(0.0, ts - started_ts)
        kind = str(item.get("type", "action"))
        payload = item.get("payload") or {}
        if kind == "invoke":
            desc = str(payload.get("action") or payload.get("target") or "")
        elif kind == "wait":
            desc = f"{payload.get('seconds', '')}s"
        elif kind == "move_keys":
            keys = ",".join(str(k) for k in payload.get("keys", []))
            desc = f"[{keys}] {payload.get('seconds', '')}s"
        elif kind == "move_keys_tick":
            chunks = payload.get("key_chunks") or []
            keys = sorted({str(k) for sub in chunks for k in sub})
            desc = f"[{','.join(keys)}]" if keys else "idle"
        elif kind == "click":
            desc = str(payload.get("target_id") or f"({payload.get('x')},{payload.get('y')})")
        else:
            desc = str(payload.get("action") or payload.get("target") or "")[:40]

        if compact and compact[-1][1] == kind == "move_keys_tick" and compact[-1][2] == desc:
            prev = compact[-1]
            compact[-1] = (prev[0], prev[1], prev[2], prev[3] + 1)
        else:
            compact.append((rel, kind, desc, 1))

    chips = []
    for rel, kind, desc, repeat in compact[-24:]:
        rep_badge = f" ×{repeat}" if repeat > 1 else ""
        desc_html = f" <span>{escape(desc)}</span>" if desc else ""
        chips.append(
            f'<span class="repro-chip mono">'
            f'<span class="repro-ts num">+{rel:.2f}s</span>'
            f'<span class="repro-op">{escape(kind)}</span>'
            f"{desc_html}{escape(rep_badge)}</span>"
        )
    raw = escape(_json(actions))
    return (
        f'<div class="repro-box">'
        f'<div class="repro-title" data-zh="复现操作时间线（共 {len(actions)} 步）">'
        f"Reproduction Action Timeline ({len(actions)} events)</div>"
        f'<div class="repro-chips">{"".join(chips)}</div>'
        f'<details class="raw-json-toggle"><summary data-zh="查看原始操作 JSON">'
        f"Inspect raw action JSON</summary>"
        f"<pre>{raw}</pre></details>"
        f"</div>"
    )


def _render_log_panel(title: str, lines: list[str], title_zh: str = "") -> str:
    if not lines:
        body = '<div class="log-empty" data-zh="时间窗口内无关联日志。">No correlated lines in window.</div>'
    else:
        rendered = []
        for line in lines:
            cls = "log-line err" if _ERROR_LINE_RE.search(line) else "log-line"
            rendered.append(f'<div class="{cls}">{escape(line)}</div>')
        body = "".join(rendered)
    zh_attr = f' data-zh="{escape(title_zh, quote=True)}"' if title_zh else ""
    return (
        f'<div class="log-box">'
        f'<div class="log-box-head"><span{zh_attr}>{escape(title)}</span>'
        f'<span class="mono num" data-zh="{len(lines)} 行">{len(lines)} lines</span></div>'
        f'<div class="log-lines mono">{body}</div>'
        f"</div>"
    )


def _render_evidence(finding: Finding, output: Path) -> str:
    shot = finding.screenshot_path
    replay = finding.replay_path
    video = finding.meta.get("video") if isinstance(finding.meta, dict) else None
    if not shot and not replay and not video:
        return ""

    thumb_html = ""
    video_html = ""
    poster_attr = ""
    links = []
    if shot:
        href = escape(_artifact_href(shot, output), quote=True)
        shot_name = escape(Path(shot).name)
        if Path(shot).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            poster_attr = f' poster="{href}"'
            thumb_html = (
                f'<button type="button" class="thumb-btn" data-lightbox-src="{href}" '
                f'data-lightbox-title="{escape(finding.title, quote=True)} · {shot_name}">'
                f'<img src="{href}" alt="{escape(finding.title, quote=True)} screenshot" '
                f'loading="lazy">'
                f'<span class="thumb-cap" data-zh="点击放大 · {shot_name}">Click to zoom · {shot_name}</span></button>'
            )
        links.append(
            f'<a class="artifact-link" href="{href}" target="_blank" rel="noopener" '
            f'data-zh="打开截图 ({shot_name})">'
            f"Open Frame ({shot_name})</a>"
        )
    if replay:
        href = escape(_artifact_href(replay, output), quote=True)
        replay_name = escape(Path(replay).name)
        links.append(
            f'<a class="artifact-link" href="{href}" target="_blank" rel="noopener" '
            f'data-zh="复现轨迹 ({replay_name})">'
            f"Repro Trace ({replay_name})</a>"
        )
    if video:
        href = escape(_artifact_href(str(video), output), quote=True)
        video_name = escape(Path(str(video)).name)
        video_html = (
            '<div class="dashcam-video-wrap">'
            f'<video class="dashcam-video" controls preload="metadata" playsinline{poster_attr}>'
            f'<source src="{href}" type="video/mp4">'
            "</video>"
            f'<span class="dashcam-video-cap" data-zh="内嵌行车记录仪 · {video_name}">'
            f"Inline Dashcam · {video_name}</span>"
            "</div>"
        )
        links.append(
            f'<a class="artifact-link" href="{href}" target="_blank" rel="noopener" '
            f'data-zh="行车记录仪视频 ({video_name})">'
            f"Dashcam Video ({video_name})</a>"
        )

    return (
        f'<div class="evidence-row">{thumb_html}{video_html}'
        f'<div class="artifact-links">'
        f'<span class="repro-title" data-zh="行车记录仪证据与产物">Dashcam Evidence &amp; Artifacts</span>'
        f'<div class="artifact-links-row">{"".join(links)}</div>'
        f"</div></div>"
    )


def _finding_card(
    finding: Finding, output: Path, started_ts: float, open_default: bool = False
) -> str:
    sev = finding.severity.value
    sev_cls = sev.lower()
    rel_sec = max(0.0, finding.first_seen_ts - started_ts)
    search_blob = " ".join(
        [
            finding.title,
            finding.category.value,
            finding.source,
            finding.sample_message,
            " ".join(finding.client_context),
            " ".join(finding.server_context),
        ]
    )
    open_attr = " open" if open_default else ""
    evidence = _render_evidence(finding, output)
    logs_html = (
        '<div class="logs-grid">'
        f"{_render_log_panel('Client Context', finding.client_context, '客户端日志上下文')}"
        f"{_render_log_panel('Server Context', finding.server_context, '服务端日志上下文')}"
        "</div>"
    )
    repro_html = _format_repro_timeline(finding.repro_actions, started_ts)

    return (
        f'<details class="finding" data-severity="{sev}" '
        f'data-category="{escape(finding.category.value, quote=True)}" '
        f'data-search="{escape(search_blob, quote=True)}"{open_attr}>'
        "<summary>"
        '<div class="finding-sum-left">'
        '<svg class="chevron" viewBox="0 0 16 16" fill="none" aria-hidden="true">'
        '<path d="M6 3.5L10.5 8L6 12.5" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
        f'<span class="sev-chip {sev_cls}">{sev}</span>'
        f'<span class="finding-title">{escape(finding.title)}</span>'
        f'<span class="tag">{escape(finding.category.value)}</span>'
        f'<span class="tag">{escape(finding.source)}</span>'
        "</div>"
        '<div class="finding-sum-right mono num">'
        f"<span>×{finding.count}</span>"
        f"<span>+{rel_sec:.2f}s</span>"
        f'<span class="tag">{escape(finding.fingerprint[:10])}</span>'
        "</div>"
        "</summary>"
        '<div class="finding-body">'
        f'<div class="diag-callout mono">{escape(finding.sample_message or "—")}</div>'
        f"{evidence}"
        f"{logs_html}"
        f"{repro_html}"
        "</div></details>"
    )


def _html_report(result: PatrolResult, output: Path, markdown_summary: str) -> str:
    passed = sum(step.ok for step in result.steps)
    total_steps = len(result.steps)
    pass_pct = (passed / total_steps * 100.0) if total_steps else 100.0
    fail_pct = 100.0 - pass_pct if total_steps else 0.0

    p0 = result.p0_count
    p1 = result.p1_count
    p2 = sum(1 for f in result.findings if f.severity == Severity.P2)
    info_cnt = sum(1 for f in result.findings if f.severity == Severity.INFO)
    total_occurrences = sum(f.count for f in result.findings)

    tel = result.telemetry or {}
    fps_min = tel.get("fps_min")
    fps_avg = tel.get("fps_avg")
    fps_max = tel.get("fps_max")
    min_fps_thresh = tel.get("min_fps_threshold")
    mem_base = tel.get("memory_baseline_mb")
    mem_peak = tel.get("memory_peak_mb")
    mem_growth_thresh = tel.get("memory_growth_threshold_mb")

    if fps_min is not None:
        fps_main = f"{fps_avg:.1f} FPS" if fps_avg is not None else f"{fps_min:.1f} FPS"
        fps_sub = f"min {fps_min:.1f} · max {fps_max:.1f}" if fps_max is not None else ""
        fps_sub_zh = f"最低 {fps_min:.1f} · 最高 {fps_max:.1f}" if fps_max is not None else ""
        fps_warn = min_fps_thresh is not None and fps_min < float(min_fps_thresh)
        fps_badge = (
            '<span class="sev-chip p1" data-zh="帧率骤降">FPS Dip</span>'
            if fps_warn
            else '<span class="sev-chip ok" data-zh="健康">Healthy</span>'
        )
    else:
        fps_main, fps_sub, fps_sub_zh, fps_badge = "—", "No FPS samples", "无帧率采样", ""

    if mem_base is not None and mem_peak is not None:
        delta = float(mem_peak) - float(mem_base)
        mem_main = f"{mem_peak:.0f} MB"
        mem_sub = f"baseline {mem_base:.0f} MB · +{delta:.0f} MB peak delta"
        mem_sub_zh = f"基线 {mem_base:.0f} MB · 峰值增量 +{delta:.0f} MB"
        mem_warn = mem_growth_thresh is not None and delta >= float(mem_growth_thresh)
        mem_badge = (
            f'<span class="sev-chip p1">+{delta:.0f} MB</span>'
            if mem_warn
            else f'<span class="sev-chip ok">+{delta:.0f} MB</span>'
        )
    else:
        mem_main, mem_sub, mem_sub_zh, mem_badge = "—", "No memory samples", "无内存采样", ""

    fps_chart = _render_svg_series_chart(
        tel.get("fps_series") or [],
        "fps",
        "Frame Rate (FPS)",
        "FPS",
        "var(--accent)",
        "grad-fps",
        threshold=float(min_fps_thresh) if min_fps_thresh is not None else None,
        threshold_mode="below",
        threshold_label=f"min {min_fps_thresh:.0f} FPS" if min_fps_thresh is not None else "",
        threshold_label_zh=f"下限 {min_fps_thresh:.0f} FPS" if min_fps_thresh is not None else "",
        title_zh="帧率曲线 (FPS)",
    )
    mem_thresh_abs = (
        float(mem_base) + float(mem_growth_thresh)
        if mem_base is not None and mem_growth_thresh is not None
        else None
    )
    mem_chart = _render_svg_series_chart(
        tel.get("memory_series") or [],
        "mb",
        "Memory Usage (MB)",
        "MB",
        "var(--ok)",
        "grad-mem",
        threshold=mem_thresh_abs,
        threshold_mode="above",
        threshold_label=f"limit {mem_thresh_abs:.0f} MB" if mem_thresh_abs is not None else "",
        threshold_label_zh=f"上限 {mem_thresh_abs:.0f} MB" if mem_thresh_abs is not None else "",
        title_zh="内存占用 (MB)",
    )

    max_step_sec = max((s.elapsed_sec for s in result.steps), default=0.001)
    step_rows = []
    for idx, step in enumerate(result.steps, start=1):
        st_cls = "pass" if step.ok else "fail"
        pct = max(4.0, min(100.0, (step.elapsed_sec / max(max_step_sec, 0.001)) * 100.0))
        sub = step.detail or str(step.data.get("detail", "")) if isinstance(step.data, dict) else step.detail
        sub_html = f'<div class="step-detail mono">{escape(sub)}</div>' if sub else ""
        step_rows.append(
            f'<div class="step-row">'
            f'<span class="step-idx mono num">#{idx}</span>'
            f'<div class="step-name-wrap">'
            f'<div class="step-name"><span class="dot {st_cls}"></span>{escape(step.name)}</div>'
            f"{sub_html}</div>"
            f'<div class="bar-track"><div class="bar-fill {st_cls}" style="width:{pct:.1f}%"></div></div>'
            f'<span class="step-time mono num">{step.elapsed_sec:.2f}s</span>'
            f"</div>"
        )
    steps_html = "".join(step_rows) or '<div class="chart-empty" data-zh="未记录执行步骤。">No steps recorded.</div>'

    categories = sorted({f.category.value for f in result.findings})
    cat_options = '<option value="ALL" data-zh="全部分类">All categories</option>' + "".join(
        f'<option value="{escape(c, quote=True)}">{escape(c)}</option>' for c in categories
    )

    sev_counts = {"ALL": len(result.findings), "P0": p0, "P1": p1, "P2": p2, "INFO": info_cnt}
    sev_buttons = "".join(
        (
            f'<button type="button" class="pill-btn" data-sev="{sev}" '
            f'aria-pressed="{str(sev == "ALL").lower()}"'
            + (f' data-zh="全部 ({sev_counts[sev]})"' if sev == "ALL" else "")
            + f">{sev} ({sev_counts[sev]})</button>"
        )
        for sev in ("ALL", "P0", "P1", "P2", "INFO")
        if sev in ("ALL", "P0", "P1", "P2") or info_cnt > 0
    )

    first_with_shot = next(
        (i for i, f in enumerate(result.findings) if f.screenshot_path),
        0 if result.findings else -1,
    )
    findings_html = "".join(
        _finding_card(f, output, result.started_ts, open_default=(idx == first_with_shot))
        for idx, f in enumerate(result.findings)
    )

    if result.findings:
        findings_section_body = (
            f'<div class="finding-list">{findings_html}</div>'
            '<div id="filter-empty" class="empty-state" hidden>'
            '<h3 data-zh="没有符合当前筛选条件的缺陷">No findings match the active filter</h3>'
            '<p data-zh="请尝试清空搜索词或切换回「全部」严重级别。">'
            "Try clearing the search query or switching back to ALL severities.</p>"
            '<button type="button" id="reset-filters" class="btn" data-zh="重置筛选">Reset Filters</button>'
            "</div>"
        )
    else:
        findings_section_body = (
            f'<div class="empty-state">{_SHIELD_OK_SVG}'
            '<h3 data-zh="全部通过 — 零缺陷检出">All Clear — Zero Findings Detected</h3>'
            '<p data-zh="本次巡检期间，客户端日志、服务端日志、视觉异常哨兵、卡死检测及性能基线均保持正常。">'
            "Client logs, server logs, visual glitch sentinels, stuck detector, and "
            "performance baselines stayed clean throughout this patrol run.</p></div>"
        )

    verdict_cls = "pass" if result.ok else "fail"
    verdict_label = "Passed" if result.ok else "Failed"
    verdict_label_zh = "通过" if result.ok else "失败"
    summary_b64 = base64.b64encode(markdown_summary.encode("utf-8")).decode("ascii")
    run_id = escape(result.run_id)
    adapter = escape(result.adapter_level.value)
    brain = escape(result.brain_name)

    return f"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenPlaytest Report · {run_id}</title>
<style>{_CSS}</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      {_LOGO_SVG}
      <span class="brand-title">OpenPlaytest</span>
      <span class="brand-sub" data-zh="游戏自动化测试框架">Playwright for Games</span>
    </div>
    <div class="topbar-actions">
      <span class="verdict-pill {verdict_cls}"><span class="verdict-dot"></span><span data-zh="{verdict_label_zh}">{verdict_label}</span></span>
      <button type="button" id="copy-summary" class="btn" data-summary-b64="{summary_b64}">Copy Summary</button>
      <button type="button" id="lang-toggle" class="btn" aria-label="切换为简体中文">中文</button>
      <button type="button" id="theme-toggle" class="btn" aria-label="Toggle color theme">
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M10 3v1.5M10 15.5V17M3 10h1.5M15.5 10H17M5.05 5.05l1.06 1.06M13.89 13.89l1.06 1.06M14.95 5.05l-1.06 1.06M6.11 13.89l-1.06 1.06" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
          <circle cx="10" cy="10" r="3" stroke="currentColor" stroke-width="1.6"/>
        </svg>
        <span id="theme-label">Light</span>
      </button>
    </div>
  </div>
</header>

<main class="container">
  <section class="hero">
    <div>
      <h1 data-zh="自动化测试巡检看板">Playtest Run Dashboard</h1>
      <div class="meta-pills">
        <span class="meta-pill"><span data-zh="运行">Run</span> <strong class="mono">{run_id}</strong></span>
        <span class="meta-pill"><span data-zh="适配器">Adapter</span> <strong>{adapter}</strong></span>
        <span class="meta-pill"><span data-zh="决策引擎">Brain</span> <strong>{brain}</strong></span>
        <span class="meta-pill"><span data-zh="耗时">Duration</span> <strong class="mono num">{result.elapsed_sec:.2f}s</strong></span>
      </div>
    </div>
  </section>

  <section class="kpi-grid" aria-label="Key Metrics">
    <div class="kpi-card">
      <span class="kpi-label" data-zh="执行步骤">Steps Executed</span>
      <div class="kpi-value-row">
        <span class="kpi-value num">{passed}/{total_steps}</span>
        <span class="sev-chip {'ok' if passed == total_steps else 'p0'} num">{pass_pct:.0f}%</span>
      </div>
      <div class="progress-track">
        <div class="progress-pass" style="width:{pass_pct:.1f}%"></div>
        <div class="progress-fail" style="width:{fail_pct:.1f}%"></div>
      </div>
      <span class="kpi-sub" data-zh="总耗时 {result.elapsed_sec:.2f}s">Total runtime {result.elapsed_sec:.2f}s</span>
    </div>

    <div class="kpi-card">
      <span class="kpi-label" data-zh="去重缺陷数">Unique Findings</span>
      <div class="kpi-value-row">
        <span class="kpi-value num">{len(result.findings)}</span>
        <span class="kpi-sub num" data-zh="{total_occurrences} 条原始事件">{total_occurrences} raw events</span>
      </div>
      <div class="sev-row">
        <span class="sev-chip p0 num">P0 · {p0}</span>
        <span class="sev-chip p1 num">P1 · {p1}</span>
        <span class="sev-chip p2 num">P2 · {p2}</span>
      </div>
    </div>

    <div class="kpi-card">
      <span class="kpi-label" data-zh="帧率 (FPS)">Frame Rate</span>
      <div class="kpi-value-row">
        <span class="kpi-value mono num">{fps_main}</span>
        {fps_badge}
      </div>
      <span class="kpi-sub mono num" data-zh="{escape(fps_sub_zh, quote=True)}">{escape(fps_sub)}</span>
    </div>

    <div class="kpi-card">
      <span class="kpi-label" data-zh="峰值内存">Peak Memory</span>
      <div class="kpi-value-row">
        <span class="kpi-value mono num">{mem_main}</span>
        {mem_badge}
      </div>
      <span class="kpi-sub mono num" data-zh="{escape(mem_sub_zh, quote=True)}">{escape(mem_sub)}</span>
    </div>
  </section>

  <section class="analytics-grid" aria-label="Telemetry and Execution Trace">
    <div class="panel">
      <div class="panel-head">
        <h2 class="panel-title" data-zh="实时遥测时序">Live Telemetry Timeline</h2>
        <span class="panel-meta mono num" data-zh="已采样 {tel.get('frame_count', 0)} 帧">{tel.get('frame_count', 0)} frames sampled</span>
      </div>
      <div class="charts-stack">
        {fps_chart}
        {mem_chart}
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2 class="panel-title" data-zh="步骤执行链路">Step Execution Trace</h2>
        <span class="panel-meta mono num" data-zh="{total_steps} 个步骤 · {result.elapsed_sec:.2f}s">{total_steps} steps · {result.elapsed_sec:.2f}s</span>
      </div>
      <div class="steps-list">{steps_html}</div>
    </div>
  </section>

  <section aria-label="Bug Triage Workbench">
    <div class="workbench-head">
      <div class="workbench-title-group">
        <h2 data-zh="缺陷排查工作台">Bug Triage Workbench</h2>
        <span id="visible-count" class="count-pill mono num">{len(result.findings)} / {len(result.findings)}</span>
      </div>
      {'<button type="button" id="toggle-all" class="btn">Expand All</button>' if result.findings else ''}
    </div>

    {f'''<div class="toolbar">
      <div class="search-wrap">
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="9" cy="9" r="5.5" stroke="currentColor" stroke-width="1.6"/>
          <path d="M13.5 13.5L17 17" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
        <input id="finding-search" class="search-input" type="search"
               placeholder="Search findings, error messages, logs, or repro actions..."
               data-zh-placeholder="搜索缺陷标题、报错信息、日志或复现操作...">
      </div>
      <div class="filter-group" role="group" aria-label="Severity filter">{sev_buttons}</div>
      <select id="cat-filter" class="cat-select" aria-label="Category filter">{cat_options}</select>
    </div>''' if result.findings else ''}

    {findings_section_body}
  </section>

  <footer class="footer">
    <span data-zh="由 OpenPlaytest 生成 · 双端黑匣子与行车记录仪测试框架">Generated by <strong>OpenPlaytest</strong> · Dual-Side Blackbox &amp; Dashcam Harness</span>
    <span class="mono" data-zh="运行 {run_id}">Run {run_id}</span>
  </footer>
</main>

<div id="lightbox" class="lightbox" hidden role="dialog" aria-modal="true" aria-label="Screenshot preview">
  <div class="lightbox-inner">
    <div class="lightbox-head">
      <span id="lightbox-title" class="mono" data-zh="捕获帧预览">Captured Frame</span>
      <button type="button" id="lightbox-close" class="btn" data-zh="关闭 (Esc)">Close (Esc)</button>
    </div>
    <img id="lightbox-img" alt="Zoomed captured game frame">
  </div>
</div>

<script>{_JS}</script>
</body>
</html>
"""


def _markdown_text(value: str) -> str:
    return escape(" ".join(value.split())).replace("\\", "\\\\").replace("|", r"\|")


def _markdown_report(result: PatrolResult) -> str:
    status = "Passed" if result.ok else "Failed"
    passed = sum(step.ok for step in result.steps)
    lines = [
        f"# Patrol report — {_markdown_text(result.run_id)}",
        "",
        f"**{status}** · {result.elapsed_sec:.2f} s · {passed}/{len(result.steps)} steps passed",
        "",
        "## Steps",
        "",
        "| Step | Status | Elapsed | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for step in result.steps:
        step_status = "Passed" if step.ok else "Failed"
        name, detail = _markdown_text(step.name), _markdown_text(step.detail)
        lines.append(f"| {name} | {step_status} | {step.elapsed_sec:.2f} s | {detail} |")
    lines.extend(("", "## Findings", ""))
    if not result.findings:
        lines.append("No findings recorded.")
    for finding in result.findings:
        title = _markdown_text(finding.title)
        message = _markdown_text(finding.sample_message)
        lines.append(f"- **{finding.severity.value} · {title}** (×{finding.count}) — {message}")
    if result.telemetry:
        lines.extend(("", "## Telemetry", ""))
        for key, value in result.telemetry.items():
            if key in {"fps_series", "memory_series"}:
                continue
            lines.append(f"- **{_markdown_text(str(key))}** — {_markdown_text(_json(value))}")
    return "\n".join(lines) + "\n"


class ReportGenerator:
    def __init__(self, cfg: ReportConfig) -> None:
        self.cfg = cfg

    def generate(self, result: PatrolResult, out_dir: str | Path) -> dict[str, str]:
        output = ensure_dir(out_dir).resolve()
        files: dict[str, Path] = {}
        if self.cfg.generate_json:
            files["json"] = output / "patrol_result.json"
        if self.cfg.generate_markdown:
            files["markdown"] = output / "PATROL_REPORT.md"
        if self.cfg.generate_html:
            files["html"] = output / "report.html"

        paths = {kind: str(path) for kind, path in files.items()}
        md = _markdown_report(result)
        if "json" in files:
            payload = result.to_dict()
            payload["report_paths"] = {**result.report_paths, **paths}
            files["json"].write_text(_json(payload) + "\n", encoding="utf-8")
        if "markdown" in files:
            files["markdown"].write_text(md, encoding="utf-8")
        if "html" in files:
            files["html"].write_text(_html_report(result, output, md), encoding="utf-8")
        return paths
