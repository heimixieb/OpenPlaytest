"""Self-contained interactive HTML dashboard generator for regression diff comparisons."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

from openplaytest.core.report import _LOGO_SVG, _SHIELD_OK_SVG

if TYPE_CHECKING:
    from openplaytest.core.diff import DiffFinding, RunDiffResult, TelemetryDelta


_DIFF_CSS = """
:root {
  --font-sans: "Inter", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", "Fira Code", ui-monospace, SFMono-Regular, monospace;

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
  --ok-soft: rgba(16, 185, 129, 0.15);
  --p0: #f43f5e;
  --p0-soft: rgba(244, 63, 94, 0.16);
  --p1: #f59e0b;
  --p1-soft: rgba(245, 158, 11, 0.16);
  --p2: #60a5fa;
  --p2-soft: rgba(96, 165, 250, 0.16);
  --neutral: #94a3b8;
  --neutral-soft: rgba(148, 163, 184, 0.14);

  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35);
  --shadow-md: 0 10px 30px rgba(0, 0, 0, 0.42);
  --glass: rgba(11, 14, 20, 0.85);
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
  --ok-soft: rgba(5, 150, 105, 0.12);
  --p0: #e11d48;
  --p0-soft: rgba(225, 29, 72, 0.11);
  --p1: #d97706;
  --p1-soft: rgba(217, 119, 6, 0.13);
  --p2: #2563eb;
  --p2-soft: rgba(37, 99, 235, 0.11);
  --neutral: #64748b;
  --neutral-soft: rgba(100, 116, 139, 0.11);

  --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06);
  --shadow-md: 0 12px 32px rgba(15, 23, 42, 0.10);
  --glass: rgba(244, 247, 251, 0.90);
  color-scheme: light;
}

*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }
body {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.55;
  background: var(--bg);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
}
h1, h2, h3, p { margin: 0; }
code, pre, .mono { font-family: var(--font-mono); }
.num { font-variant-numeric: tabular-nums; }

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
  padding: 0.75rem clamp(1rem, 3vw, 2rem);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
}
.brand {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  min-width: 0;
}
.brand-mark {
  width: 32px;
  height: 32px;
  border-radius: 0.55rem;
  background: linear-gradient(135deg, rgba(56, 189, 248, 0.2), rgba(16, 185, 129, 0.2));
  border: 1px solid var(--border-strong);
  display: grid;
  place-items: center;
  color: var(--accent);
  flex-shrink: 0;
}
.brand-title {
  font-size: 0.98rem;
  font-weight: 700;
  letter-spacing: -0.01em;
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
.brand-sub {
  font-size: 0.76rem;
  color: var(--ink-muted);
  display: flex;
  gap: 0.55rem;
  flex-wrap: wrap;
  margin-top: 0.1rem;
}
.topbar-actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.42rem 0.78rem;
  font: inherit;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--ink);
  background: var(--bg-card);
  border: 1px solid var(--border-strong);
  border-radius: 0.5rem;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}
.btn:hover { background: var(--bg-hover); border-color: var(--accent); }
.btn.copied { border-color: var(--ok); color: var(--ok); }

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.42rem;
  padding: 0.22rem 0.65rem;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.status-pill::before {
  content: "";
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: currentColor;
}
.status-pill.pass { color: var(--ok); background: var(--ok-soft); border: 1px solid rgba(16, 185, 129, 0.3); }
.status-pill.fail { color: var(--p0); background: var(--p0-soft); border: 1px solid rgba(244, 63, 94, 0.32); }

.shell {
  max-width: 1280px;
  margin: 0 auto;
  padding: 1.5rem clamp(1rem, 3vw, 2rem) 3.5rem;
  display: grid;
  gap: 1.35rem;
}

/* Baseline vs Candidate Compare Banner */
.compare-strip {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 0.9rem;
  align-items: stretch;
}
.run-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.85rem;
  padding: 0.95rem 1.1rem;
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  min-width: 0;
}
.run-card.candidate { border-color: rgba(56, 189, 248, 0.35); }
.run-role {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--ink-muted);
}
.run-id {
  font-size: 0.95rem;
  font-weight: 700;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.run-meta {
  display: flex;
  gap: 0.6rem;
  flex-wrap: wrap;
  font-size: 0.76rem;
  color: var(--ink-secondary);
}
.compare-arrow {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  align-self: center;
  border-radius: 999px;
  background: var(--bg-card);
  border: 1px solid var(--border-strong);
  color: var(--accent);
  font-size: 1rem;
  font-weight: 700;
}

/* KPI Grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 0.85rem;
}
.kpi {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.85rem;
  padding: 0.95rem 1.05rem;
  box-shadow: var(--shadow-sm);
  position: relative;
  overflow: hidden;
}
.kpi::before {
  content: "";
  position: absolute;
  inset: 0 0 auto 0;
  height: 3px;
  background: var(--border);
}
.kpi.ok::before { background: var(--ok); }
.kpi.danger::before { background: var(--p0); }
.kpi.warn::before { background: var(--p1); }
.kpi.accent::before { background: var(--accent); }
.kpi-label {
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--ink-muted);
}
.kpi-value {
  margin-top: 0.35rem;
  font-size: 1.55rem;
  font-weight: 800;
  letter-spacing: -0.02em;
  line-height: 1.15;
}
.kpi-value.ok { color: var(--ok); }
.kpi-value.danger { color: var(--p0); }
.kpi-value.warn { color: var(--p1); }
.kpi-sub {
  margin-top: 0.35rem;
  font-size: 0.75rem;
  color: var(--ink-secondary);
  display: flex;
  gap: 0.45rem;
  flex-wrap: wrap;
}

/* Section Panels */
.grid-2 {
  display: grid;
  grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.55fr);
  gap: 1.1rem;
}
.panel {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.9rem;
  padding: 1.15rem 1.25rem;
  box-shadow: var(--shadow-sm);
  min-width: 0;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 0.9rem;
}
.panel-title {
  font-size: 0.92rem;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.panel-sub {
  font-size: 0.75rem;
  color: var(--ink-muted);
}
.chart-legend {
  display: flex;
  align-items: center;
  gap: 0.85rem;
  font-size: 0.74rem;
  color: var(--ink-secondary);
  margin-bottom: 0.5rem;
  flex-wrap: wrap;
}
.legend-item { display: inline-flex; align-items: center; gap: 0.35rem; }
.legend-swatch { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }

.svg-chart { width: 100%; height: auto; display: block; }

/* Telemetry Delta Table */
.table-wrap { overflow-x: auto; }
table.delta-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
}
table.delta-table th {
  text-align: left;
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--ink-muted);
  padding: 0.5rem 0.65rem;
  border-bottom: 1px solid var(--border);
}
table.delta-table th.num, table.delta-table td.num {
  text-align: right;
  white-space: nowrap;
}
.change-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.45rem;
  white-space: nowrap;
}
table.delta-table td {
  padding: 0.58rem 0.65rem;
  border-bottom: 1px solid var(--border);
  color: var(--ink);
  vertical-align: middle;
}
table.delta-table tbody tr:last-child td { border-bottom: none; }
table.delta-table tbody tr:hover { background: var(--bg-hover); }

.dir-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.16rem 0.5rem;
  border-radius: 999px;
  font-size: 0.7rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.dir-badge.improved { color: var(--ok); background: var(--ok-soft); }
.dir-badge.regressed { color: var(--p0); background: var(--p0-soft); }
.dir-badge.neutral { color: var(--neutral); background: var(--neutral-soft); }

.bar-track {
  width: 56px;
  height: 7px;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 999px;
  overflow: hidden;
  display: inline-block;
  flex-shrink: 0;
}
.bar-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--accent);
}
.bar-fill.improved { background: var(--ok); }
.bar-fill.regressed { background: var(--p0); }

/* Findings Toolbar & Cards */
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 0.9rem;
}
.filter-group {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  flex-wrap: wrap;
}
.pill-btn {
  padding: 0.32rem 0.68rem;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--bg-inset);
  color: var(--ink-secondary);
  font: inherit;
  font-size: 0.75rem;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}
.pill-btn:hover { color: var(--ink); border-color: var(--accent); }
.pill-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent);
}
.pill-btn.active[data-status="new"] { background: var(--p0-soft); color: var(--p0); border-color: var(--p0); }
.pill-btn.active[data-status="fixed"] { background: var(--ok-soft); color: var(--ok); border-color: var(--ok); }
.pill-btn.active[data-status="persisting"] { background: var(--p1-soft); color: var(--p1); border-color: var(--p1); }

.search-box {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.search-input {
  width: 240px;
  padding: 0.38rem 0.7rem;
  border-radius: 0.5rem;
  border: 1px solid var(--border-strong);
  background: var(--bg-inset);
  color: var(--ink);
  font: inherit;
  font-size: 0.8rem;
}
.search-input:focus { outline: none; border-color: var(--accent); }
.shown-counter { font-size: 0.75rem; color: var(--ink-muted); }

.finding-list { display: grid; gap: 0.65rem; }
details.finding {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  overflow: hidden;
  transition: border-color 0.15s ease;
}
details.finding[data-status="new"] { border-left: 3px solid var(--p0); }
details.finding[data-status="fixed"] { border-left: 3px solid var(--ok); }
details.finding[data-status="persisting"] { border-left: 3px solid var(--p1); }
details.finding[open] { border-color: var(--border-strong); }
details.finding summary {
  list-style: none;
  cursor: pointer;
  padding: 0.72rem 0.9rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
}
details.finding summary::-webkit-details-marker { display: none; }
.finding-left {
  display: flex;
  align-items: center;
  gap: 0.48rem;
  flex-wrap: wrap;
  min-width: 0;
}
.finding-right {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  font-size: 0.76rem;
  color: var(--ink-secondary);
}
.chevron {
  width: 15px;
  height: 15px;
  color: var(--ink-muted);
  transition: transform 0.15s ease;
  flex-shrink: 0;
}
details.finding[open] .chevron { transform: rotate(90deg); }

.diff-chip {
  font-size: 0.68rem;
  font-weight: 800;
  letter-spacing: 0.05em;
  padding: 0.14rem 0.48rem;
  border-radius: 0.38rem;
  text-transform: uppercase;
}
.diff-chip.new { color: var(--p0); background: var(--p0-soft); }
.diff-chip.fixed { color: var(--ok); background: var(--ok-soft); }
.diff-chip.persisting { color: var(--p1); background: var(--p1-soft); }

.sev-chip {
  font-size: 0.68rem;
  font-weight: 800;
  padding: 0.14rem 0.45rem;
  border-radius: 0.38rem;
}
.sev-chip.p0 { color: var(--p0); background: var(--p0-soft); }
.sev-chip.p1 { color: var(--p1); background: var(--p1-soft); }
.sev-chip.p2 { color: var(--p2); background: var(--p2-soft); }

.tag {
  font-size: 0.71rem;
  padding: 0.12rem 0.45rem;
  border-radius: 0.38rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  color: var(--ink-secondary);
}
.finding-title { font-weight: 600; color: var(--ink); }
.finding-body {
  padding: 0 0.9rem 0.9rem;
  border-top: 1px solid var(--border);
  display: grid;
  gap: 0.65rem;
}
.diag-callout {
  margin-top: 0.7rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 0.55rem;
  padding: 0.65rem 0.8rem;
  font-size: 0.78rem;
  color: var(--ink);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.delta-meta-row {
  display: flex;
  gap: 1rem;
  flex-wrap: wrap;
  font-size: 0.76rem;
  color: var(--ink-secondary);
}

.empty-state {
  text-align: center;
  padding: 2.2rem 1rem;
  display: grid;
  place-items: center;
  gap: 0.55rem;
  color: var(--ink-secondary);
}
.empty-state svg { width: 44px; height: 44px; color: var(--ok); }
.empty-state h3 { font-size: 0.96rem; color: var(--ink); }
.empty-state p { font-size: 0.8rem; max-width: 440px; }

.verdict-bar {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 0.7rem;
  padding: 0.72rem 1rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  flex-wrap: wrap;
  font-size: 0.8rem;
}
.verdict-bar.pass { border-color: rgba(16, 185, 129, 0.35); }
.verdict-bar.fail { border-color: rgba(244, 63, 94, 0.35); }

footer.foot {
  text-align: center;
  font-size: 0.74rem;
  color: var(--ink-muted);
  padding-top: 0.4rem;
}

@media (max-width: 980px) {
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .grid-2 { grid-template-columns: 1fr; }
  .compare-strip { grid-template-columns: 1fr; }
  .compare-arrow { transform: rotate(90deg); }
}
"""


def _render_severity_svg(diff: RunDiffResult) -> str:
    severities = ("P0", "P1", "P2")
    base_vals = [int(diff.baseline_severity_counts.get(s, 0)) for s in severities]
    cand_vals = [int(diff.candidate_severity_counts.get(s, 0)) for s in severities]
    new_vals = [int(diff.new_severity_counts.get(s, 0)) for s in severities]
    raw_max = max([1, *base_vals, *cand_vals, *new_vals])
    max_val = raw_max if raw_max <= 1 or raw_max % 2 == 0 else raw_max + 1

    width, height = 460, 224
    pad_l, pad_r, pad_t, pad_b = 36, 16, 26, 34
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    parts = [
        f'<svg class="svg-chart" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Severity comparison across Baseline, Candidate, and New Regressions">'
    ]
    # Horizontal integer gridlines
    fracs = (0.0, 1.0) if max_val == 1 else (0.0, 0.5, 1.0)
    for frac in fracs:
        y = pad_t + plot_h * (1.0 - frac)
        val = int(round(max_val * frac))
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
            f'stroke="var(--border)" stroke-dasharray="3 3" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'fill="var(--ink-muted)" font-size="10" class="mono">{val}</text>'
        )

    group_w = plot_w / len(severities)
    bar_w = 24.0
    bar_gap = 6.0
    total_bars_w = 3 * bar_w + 2 * bar_gap
    colors = ("#64748b", "#38bdf8", "#f43f5e")

    for idx, sev in enumerate(severities):
        gx = pad_l + idx * group_w + (group_w - total_bars_w) / 2.0
        vals = (base_vals[idx], cand_vals[idx], new_vals[idx])
        for b_idx, val in enumerate(vals):
            bx = gx + b_idx * (bar_w + bar_gap)
            bh = (val / max_val) * plot_h if val > 0 else 2.0
            by = pad_t + plot_h - bh
            opacity = "0.95" if val > 0 else "0.28"
            parts.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                f'rx="4" fill="{colors[b_idx]}" opacity="{opacity}"/>'
            )
            parts.append(
                f'<text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" '
                f'fill="var(--ink-secondary)" font-size="10" font-weight="700" class="mono">{val}</text>'
            )
        cx = pad_l + idx * group_w + group_w / 2.0
        parts.append(
            f'<text x="{cx:.1f}" y="{height - 10}" text-anchor="middle" '
            f'fill="var(--ink)" font-size="11" font-weight="700">{sev}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def _fmt_num(val: float | None, *, signed: bool = False, unit: str = "") -> str:
    if val is None:
        return "—"
    suffix = f" {unit}" if unit else ""
    if abs(val - round(val)) < 1e-6 and unit in {"steps", "clients"}:
        return f"{int(round(val)):+d}{suffix}" if signed else f"{int(round(val))}{suffix}"
    return (f"{val:+.2f}" if signed else f"{val:.2f}") + suffix


def _render_telemetry_table(deltas: list[TelemetryDelta]) -> str:
    if not deltas:
        return (
            '<div class="empty-state">'
            '<p data-zh="这两次运行未记录数值型遥测指标。">'
            "No numeric telemetry metrics recorded in these runs.</p>"
            "</div>"
        )
    dir_zh_map = {"improved": "改善", "regressed": "退化", "neutral": "持平"}
    metric_zh_map = {
        "Elapsed": "总耗时",
        "FPS avg": "平均帧率 (FPS)",
        "FPS min": "最低帧率 (FPS)",
        "Memory peak": "峰值内存",
        "Memory baseline": "基线内存",
        "Steps passed": "通过步骤",
        "Clients passed": "通过客户端",
    }
    rows: list[str] = []
    for d in deltas:
        pct_str = f"{d.pct_change:+.1f}%" if d.pct_change is not None else "—"
        bar_pct = min(100.0, abs(d.pct_change)) if d.pct_change is not None else 0.0
        if bar_pct == 0.0 and d.delta:
            bar_pct = 18.0
        bar_cls = d.direction if d.direction in {"improved", "regressed"} else ""
        dir_zh = dir_zh_map.get(d.direction, d.direction)
        label_zh = metric_zh_map.get(d.label, d.label)
        label_zh_attr = f' data-zh="{escape(label_zh, quote=True)}"' if label_zh != d.label else ""
        rows.append(
            "<tr>"
            f"<td><strong{label_zh_attr}>{escape(d.label)}</strong></td>"
            f'<td class="num mono">{escape(_fmt_num(d.baseline, unit=d.unit))}</td>'
            f'<td class="num mono">{escape(_fmt_num(d.candidate, unit=d.unit))}</td>'
            f'<td class="num mono">{escape(_fmt_num(d.delta, signed=True, unit=d.unit))}</td>'
            f'<td class="num mono"><span class="change-cell"><span>{escape(pct_str)}</span>'
            f'<span class="bar-track" aria-hidden="true">'
            f'<span class="bar-fill {bar_cls}" style="width:{bar_pct:.1f}%"></span>'
            f"</span></span></td>"
            f'<td><span class="dir-badge {escape(d.direction)}" data-zh="{escape(dir_zh, quote=True)}">'
            f"{escape(d.direction)}</span></td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table class="delta-table">'
        "<thead><tr>"
        '<th data-zh="指标">Metric</th>'
        '<th class="num" data-zh="基线">Baseline</th>'
        '<th class="num" data-zh="候选">Candidate</th>'
        '<th class="num" data-zh="差值">Delta</th>'
        '<th class="num" data-zh="变化率">Change</th>'
        '<th data-zh="状态">Status</th>'
        "</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _render_diff_finding_card(finding: DiffFinding, open_default: bool = False) -> str:
    status = finding.status
    badge_label = {"new": "+NEW", "fixed": "FIXED", "persisting": "PERSISTING"}.get(status, status.upper())
    badge_label_zh = {"new": "+新增", "fixed": "已修复", "persisting": "持续存在"}.get(status, badge_label)
    sev = (finding.severity or "P2").upper()
    sev_cls = sev.lower() if sev in {"P0", "P1", "P2"} else "p2"
    delta_sign = f"{finding.count_delta:+d}" if finding.count_delta != 0 else "±0"
    transition = f"{finding.baseline_count} → {finding.candidate_count} ({delta_sign})"
    client_tags = "".join(
        f'<span class="tag mono">{escape(cid)}</span>' for cid in finding.client_ids
    )
    search_blob = " ".join(
        [
            status,
            sev,
            finding.category,
            finding.title,
            finding.source,
            finding.sample_message,
            " ".join(finding.client_ids),
            finding.fingerprint,
        ]
    )
    open_attr = " open" if open_default else ""
    return (
        f'<details class="finding" data-status="{escape(status, quote=True)}" '
        f'data-severity="{escape(sev, quote=True)}" '
        f'data-search="{escape(search_blob.lower(), quote=True)}"{open_attr}>'
        "<summary>"
        '<div class="finding-left">'
        '<svg class="chevron" viewBox="0 0 16 16" fill="none" aria-hidden="true">'
        '<path d="M6 3.5L10.5 8L6 12.5" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
        f'<span class="diff-chip {escape(status)}" data-zh="{escape(badge_label_zh, quote=True)}">{badge_label}</span>'
        f'<span class="sev-chip {sev_cls}">{escape(sev)}</span>'
        f'<span class="finding-title">{escape(finding.title or "Untitled finding")}</span>'
        f'<span class="tag">{escape(finding.category or "unknown")}</span>'
        f'<span class="tag">{escape(finding.source or "unknown")}</span>'
        f"{client_tags}"
        "</div>"
        '<div class="finding-right mono num">'
        f"<span>{escape(transition)}</span>"
        f'<span class="tag" title="{escape(finding.fingerprint, quote=True)}">'
        f"{escape(finding.fingerprint if len(finding.fingerprint) <= 14 else finding.fingerprint[:12] + '…')}</span>"
        "</div>"
        "</summary>"
        '<div class="finding-body">'
        f'<div class="diag-callout mono">{escape(finding.sample_message or "No sample message recorded.")}</div>'
        '<div class="delta-meta-row mono">'
        f'<span><span data-zh="基线次数">Baseline count</span>: <strong>{finding.baseline_count}</strong></span>'
        f'<span><span data-zh="候选次数">Candidate count</span>: <strong>{finding.candidate_count}</strong></span>'
        f'<span><span data-zh="变化">Delta</span>: <strong>{delta_sign}</strong></span>'
        f'<span><span data-zh="指纹">Fingerprint</span>: <strong>{escape(finding.fingerprint)}</strong></span>'
        "</div>"
        "</div></details>"
    )


def _telemetry_kpi_summary(deltas: list[TelemetryDelta]) -> tuple[str, str, str, str, str]:
    regressed = [d for d in deltas if d.direction == "regressed"]
    improved = [d for d in deltas if d.direction == "improved"]
    if not deltas:
        return "—", "—", "No telemetry", "无遥测数据", ""
    if regressed:
        first = regressed[0]
        val = f"{len(regressed)} regressed"
        val_zh = f"{len(regressed)} 项退化"
        sub = f"{first.label}: {_fmt_num(first.delta, signed=True, unit=first.unit)}"
        return val, val_zh, sub, sub, "warn"
    if improved:
        first = improved[0]
        val = f"{len(improved)} improved"
        val_zh = f"{len(improved)} 项改善"
        sub = f"{first.label}: {_fmt_num(first.delta, signed=True, unit=first.unit)}"
        return val, val_zh, sub, sub, "ok"
    return "Stable", "平稳", f"{len(deltas)} metric(s) neutral", f"{len(deltas)} 项指标持平", "accent"


def render_diff_html(diff: RunDiffResult, *, title: str = "OpenPlaytest Regression Diff") -> str:
    """Render a self-contained Observatory Dark/Light HTML regression diff report."""
    from openplaytest.core.diff import render_diff_markdown

    markdown_text = render_diff_markdown(diff, title=title)
    md_escaped = escape(markdown_text, quote=False).replace("</script>", "<\\/script>")

    all_findings = [*diff.new_findings, *diff.fixed_findings, *diff.persisting_findings]
    new_count = len(diff.new_findings)
    fixed_count = len(diff.fixed_findings)
    persisting_count = len(diff.persisting_findings)

    unit_label = "clients" if diff.mode == "stress" else "steps"
    unit_label_zh = "客户端" if diff.mode == "stress" else "步骤"
    base_prog = f"{diff.steps_baseline.get('passed', 0)}/{diff.steps_baseline.get('total', 0)} {unit_label}"
    base_prog_zh = f"{diff.steps_baseline.get('passed', 0)}/{diff.steps_baseline.get('total', 0)} {unit_label_zh}"
    cand_prog = f"{diff.steps_candidate.get('passed', 0)}/{diff.steps_candidate.get('total', 0)} {unit_label}"
    cand_prog_zh = f"{diff.steps_candidate.get('passed', 0)}/{diff.steps_candidate.get('total', 0)} {unit_label_zh}"

    verdict_cls = "pass" if diff.passed else "fail"
    verdict_badge = "NO REGRESSIONS" if diff.passed else "REGRESSION DETECTED"
    verdict_badge_zh = "无回归" if diff.passed else "检出回归"
    new_kpi_cls = "danger" if new_count > 0 else "ok"
    fixed_kpi_cls = "ok" if fixed_count > 0 else "accent"
    persisting_kpi_cls = "warn" if persisting_count > 0 else ""

    tel_val, tel_val_zh, tel_sub, tel_sub_zh, tel_cls = _telemetry_kpi_summary(diff.telemetry_deltas)
    title_zh = "OpenPlaytest 回归对比看板" if title == "OpenPlaytest Regression Diff" else title

    cards_html = "".join(
        _render_diff_finding_card(f, open_default=(idx < 2 and f.status == "new"))
        for idx, f in enumerate(all_findings)
    )
    if not all_findings:
        empty_html = (
            '<div class="empty-state" id="empty-state">'
            f"{_SHIELD_OK_SVG}"
            "<h3>Zero Findings Across Both Runs</h3>"
            '<p data-zh="基线与候选两次运行均未记录任何缺陷。">'
            "Both Baseline and Candidate runs completed with zero recorded defects.</p>"
            "</div>"
        )
    else:
        empty_html = (
            '<div class="empty-state" id="empty-state" hidden>'
            f"{_SHIELD_OK_SVG}"
            "<h3>No Matching Findings</h3>"
            '<p data-zh="当前状态、严重级别或搜索条件下没有匹配的缺陷差异。">'
            "No diff findings match the current status, severity, or search filter.</p>"
            "</div>"
        )

    counter_hidden = " hidden" if not all_findings else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · OpenPlaytest</title>
<style>{_DIFF_CSS}</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <div class="brand-mark">{_LOGO_SVG}</div>
      <div>
        <div class="brand-title">
          <span data-zh="{escape(title_zh, quote=True)}">{escape(title)}</span>
          <span data-zh="{verdict_badge_zh}" class="status-pill {verdict_cls}">{verdict_badge}</span>
        </div>
        <div class="brand-sub mono">
          <span data-zh="模式: {escape(diff.mode)}">Mode: {escape(diff.mode)}</span>
          <span>·</span>
          <span data-zh="门禁: --fail-on-new {escape(diff.fail_on_new)}">Gate: --fail-on-new {escape(diff.fail_on_new)}</span>
        </div>
      </div>
    </div>
    <div class="topbar-actions">
      <button type="button" class="btn" id="copy-md-btn">Copy Markdown</button>
      <button type="button" class="btn" id="lang-toggle" aria-label="切换为简体中文">中文</button>
      <button type="button" class="btn" id="theme-toggle">Light Mode</button>
    </div>
  </div>
</header>

<main class="shell">
  <section class="compare-strip" aria-label="Run comparison">
    <div class="run-card baseline">
      <div class="run-role">
        <span data-zh="基线运行 (Baseline)">Baseline Run</span>
        <span class="status-pill {'pass' if diff.baseline_ok else 'fail'}" data-zh="{'通过' if diff.baseline_ok else '失败'}">{'PASS' if diff.baseline_ok else 'FAIL'}</span>
      </div>
      <div class="run-id mono" title="{escape(diff.baseline_run_id or '—', quote=True)}">{escape(diff.baseline_run_id or '—')}</div>
      <div class="run-meta">
        <span><span data-zh="项目">Project</span>: <strong>{escape(diff.baseline_project or '—')}</strong></span>
        <span>·</span>
        <span class="mono" data-zh="{escape(base_prog_zh, quote=True)}">{escape(base_prog)}</span>
        <span>·</span>
        <span class="mono">P0:{diff.baseline_severity_counts.get('P0', 0)} P1:{diff.baseline_severity_counts.get('P1', 0)} P2:{diff.baseline_severity_counts.get('P2', 0)}</span>
      </div>
    </div>
    <div class="compare-arrow" aria-hidden="true">→</div>
    <div class="run-card candidate">
      <div class="run-role">
        <span data-zh="候选运行 (Candidate)">Candidate Run</span>
        <span class="status-pill {'pass' if diff.candidate_ok else 'fail'}" data-zh="{'通过' if diff.candidate_ok else '失败'}">{'PASS' if diff.candidate_ok else 'FAIL'}</span>
      </div>
      <div class="run-id mono" title="{escape(diff.candidate_run_id or '—', quote=True)}">{escape(diff.candidate_run_id or '—')}</div>
      <div class="run-meta">
        <span><span data-zh="项目">Project</span>: <strong>{escape(diff.candidate_project or '—')}</strong></span>
        <span>·</span>
        <span class="mono" data-zh="{escape(cand_prog_zh, quote=True)}">{escape(cand_prog)}</span>
        <span>·</span>
        <span class="mono">P0:{diff.candidate_severity_counts.get('P0', 0)} P1:{diff.candidate_severity_counts.get('P1', 0)} P2:{diff.candidate_severity_counts.get('P2', 0)}</span>
      </div>
    </div>
  </section>

  <section class="kpi-grid" aria-label="Diff KPIs">
    <div class="kpi {'ok' if diff.passed else 'danger'}">
      <div class="kpi-label" data-zh="回归门禁">Regression Gate</div>
      <div class="kpi-value {'ok' if diff.passed else 'danger'}" data-zh="{'通过' if diff.passed else '未通过'}">{'PASSED' if diff.passed else 'FAILED'}</div>
      <div class="kpi-sub" data-zh="阈值: {escape(diff.fail_on_new)}">Threshold: {escape(diff.fail_on_new)}</div>
    </div>
    <div class="kpi {new_kpi_cls}">
      <div class="kpi-label" data-zh="新增回归">New Regressions</div>
      <div class="kpi-value num {new_kpi_cls}">{new_count}</div>
      <div class="kpi-sub mono">P0:{diff.new_severity_counts.get('P0', 0)} · P1:{diff.new_severity_counts.get('P1', 0)} · P2:{diff.new_severity_counts.get('P2', 0)}</div>
    </div>
    <div class="kpi {fixed_kpi_cls}">
      <div class="kpi-label" data-zh="已修复缺陷">Fixed Findings</div>
      <div class="kpi-value num {fixed_kpi_cls}">{fixed_count}</div>
      <div class="kpi-sub mono">P0:{diff.fixed_severity_counts.get('P0', 0)} · P1:{diff.fixed_severity_counts.get('P1', 0)} · P2:{diff.fixed_severity_counts.get('P2', 0)}</div>
    </div>
    <div class="kpi {persisting_kpi_cls}">
      <div class="kpi-label" data-zh="持续存在">Persisting</div>
      <div class="kpi-value num {persisting_kpi_cls}">{persisting_count}</div>
      <div class="kpi-sub" data-zh="指纹未变">Unchanged fingerprint</div>
    </div>
    <div class="kpi {tel_cls}">
      <div class="kpi-label" data-zh="遥测趋势">Telemetry Trend</div>
      <div class="kpi-value {tel_cls}" style="font-size:1.25rem; padding-top:0.2rem;" data-zh="{escape(tel_val_zh, quote=True)}">{escape(tel_val)}</div>
      <div class="kpi-sub" data-zh="{escape(tel_sub_zh, quote=True)}">{escape(tel_sub)}</div>
    </div>
  </section>

  <div class="verdict-bar {verdict_cls}">
    <span><strong data-zh="门禁结论:">Gate Verdict:</strong> {escape(diff.verdict)}</span>
    <span class="mono" style="color:var(--ink-muted)" data-zh="累计追踪：{len(all_findings)} 项去重缺陷">Total tracked: {len(all_findings)} unique finding(s)</span>
  </div>

  <section class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="严重级别对比">Severity Breakdown</h2>
          <p class="panel-sub" data-zh="按严重级别统计的去重缺陷数">Unique findings by severity tier</p>
        </div>
      </div>
      <div class="chart-legend">
        <span class="legend-item"><span class="legend-swatch" style="background:#64748b"></span><span data-zh="基线">Baseline</span></span>
        <span class="legend-item"><span class="legend-swatch" style="background:#38bdf8"></span><span data-zh="候选">Candidate</span></span>
        <span class="legend-item"><span class="legend-swatch" style="background:#f43f5e"></span><span data-zh="新增回归">New Regressions</span></span>
      </div>
      {_render_severity_svg(diff)}
    </div>

    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="遥测与完成度变化">Telemetry &amp; Completion Deltas</h2>
          <p class="panel-sub" data-zh="基线与候选运行指标对比">Baseline vs Candidate runtime metrics</p>
        </div>
      </div>
      {_render_telemetry_table(diff.telemetry_deltas)}
    </div>
  </section>

  <section class="panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title" data-zh="缺陷差异浏览器">Findings Diff Explorer</h2>
        <p class="panel-sub" data-zh="按指纹筛选新增回归、已修复与持续存在的缺陷">Filter regressions, fixes, and persisting issues by fingerprint</p>
      </div>
      <span class="shown-counter mono" id="shown-counter"{counter_hidden}>{len(all_findings)} / {len(all_findings)} shown</span>
    </div>

    <div class="toolbar">
      <div class="filter-group" id="status-filters" role="group" aria-label="Filter by diff status">
        <button type="button" class="pill-btn active" data-status="all" data-zh="全部 ({len(all_findings)})">All ({len(all_findings)})</button>
        <button type="button" class="pill-btn" data-status="new" data-zh="新增 ({new_count})">New ({new_count})</button>
        <button type="button" class="pill-btn" data-status="fixed" data-zh="已修复 ({fixed_count})">Fixed ({fixed_count})</button>
        <button type="button" class="pill-btn" data-status="persisting" data-zh="持续 ({persisting_count})">Persisting ({persisting_count})</button>
      </div>
      <div class="search-box">
        <div class="filter-group" id="sev-filters" role="group" aria-label="Filter by severity">
          <button type="button" class="pill-btn active" data-sev="all" data-zh="全部级别">Any Sev</button>
          <button type="button" class="pill-btn" data-sev="P0">P0</button>
          <button type="button" class="pill-btn" data-sev="P1">P1</button>
          <button type="button" class="pill-btn" data-sev="P2">P2</button>
        </div>
        <input type="search" class="search-input" id="search-input" placeholder="Search title, category, message..." data-zh-placeholder="搜索标题、分类或报错信息...">
      </div>
    </div>

    <div class="finding-list" id="finding-list">
      {cards_html}
    </div>
    {empty_html}
  </section>

  <footer class="foot" data-zh="由 OpenPlaytest 回归对比看板生成 · 零依赖单文件 HTML">Generated by OpenPlaytest Regression Diff Dashboard · Zero-dependency self-contained HTML</footer>
</main>

<script id="diff-markdown-data" type="text/plain">{md_escaped}</script>
<script>
(function() {{
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  let currentLang = 'en';
  let copySuccessActive = false;

  function detectInitialLang() {{
    try {{
      const q = new URLSearchParams(window.location.search).get('lang');
      if (q === 'zh' || q === 'zh-CN') return 'zh';
      if (q === 'en') return 'en';
    }} catch (e) {{}}
    try {{
      const saved = localStorage.getItem('openplaytest-lang');
      if (saved === 'zh' || saved === 'en') return saved;
    }} catch (e) {{}}
    return 'en';
  }}

  function syncDynamicLabels() {{
    const t = root.getAttribute('data-theme') || 'dark';
    themeBtn.textContent = currentLang === 'zh'
      ? (t === 'light' ? '深色模式' : '浅色模式')
      : (t === 'light' ? 'Dark Mode' : 'Light Mode');
    if (langBtn) {{
      langBtn.textContent = currentLang === 'zh' ? 'EN' : '中文';
      langBtn.setAttribute(
        'aria-label',
        currentLang === 'zh' ? 'Switch to English' : '切换为简体中文'
      );
    }}
    if (copyBtn && !copySuccessActive) {{
      copyBtn.textContent = currentLang === 'zh' ? '复制 Markdown' : 'Copy Markdown';
    }}
  }}

  function applyTheme(t) {{
    root.setAttribute('data-theme', t);
    try {{ localStorage.setItem('openplaytest-diff-theme', t); }} catch (e) {{}}
    syncDynamicLabels();
  }}
  try {{
    const saved = localStorage.getItem('openplaytest-diff-theme');
    if (saved === 'light' || saved === 'dark') {{
      applyTheme(saved);
    }} else {{
      syncDynamicLabels();
    }}
  }} catch (e) {{
    syncDynamicLabels();
  }}
  themeBtn.addEventListener('click', function() {{
    applyTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light');
  }});

  const mdText = document.getElementById('diff-markdown-data').textContent || '';
  copyBtn.addEventListener('click', function() {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(mdText).then(function() {{
        copySuccessActive = true;
        copyBtn.textContent = currentLang === 'zh' ? '已复制！' : 'Copied!';
        copyBtn.classList.add('copied');
        setTimeout(function() {{
          copySuccessActive = false;
          copyBtn.classList.remove('copied');
          syncDynamicLabels();
        }}, 1600);
      }});
    }}
  }});

  let activeStatus = 'all';
  let activeSev = 'all';
  const cards = Array.from(document.querySelectorAll('#finding-list details.finding'));
  const searchInput = document.getElementById('search-input');
  const counter = document.getElementById('shown-counter');
  const emptyState = document.getElementById('empty-state');

  function updateFilters() {{
    const q = (searchInput.value || '').trim().toLowerCase();
    let shown = 0;
    cards.forEach(function(card) {{
      const okStatus = activeStatus === 'all' || card.dataset.status === activeStatus;
      const okSev = activeSev === 'all' || card.dataset.severity === activeSev;
      const okSearch = !q || (card.dataset.search || '').includes(q);
      const visible = okStatus && okSev && okSearch;
      card.hidden = !visible;
      if (visible) shown++;
    }});
    if (counter && cards.length > 0) {{
      counter.textContent = currentLang === 'zh'
        ? ('已显示 ' + shown + ' / ' + cards.length + ' 项')
        : (shown + ' / ' + cards.length + ' shown');
    }}
    if (emptyState) {{
      emptyState.hidden = shown > 0;
    }}
  }}

  function applyLang(lang, persist) {{
    currentLang = lang === 'zh' ? 'zh' : 'en';
    root.lang = currentLang === 'zh' ? 'zh-CN' : 'en';
    document.querySelectorAll('[data-zh]').forEach(function(el) {{
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = currentLang === 'zh' ? el.dataset.zh : el.dataset.en;
    }});
    document.querySelectorAll('[data-zh-placeholder]').forEach(function(el) {{
      if (el.dataset.enPlaceholder === undefined) el.dataset.enPlaceholder = el.placeholder || '';
      el.placeholder = currentLang === 'zh' ? el.dataset.zhPlaceholder : el.dataset.enPlaceholder;
    }});
    if (emptyState) {{
      const h3 = emptyState.querySelector('h3');
      if (h3) {{
        if (h3.dataset.en === undefined) h3.dataset.en = h3.textContent;
        const zhMap = {{
          'Zero Findings Across Both Runs': '两次运行均零缺陷',
          'No Matching Findings': '无匹配缺陷'
        }};
        h3.textContent = currentLang === 'zh' ? (zhMap[h3.dataset.en] || h3.dataset.en) : h3.dataset.en;
      }}
    }}
    if (persist) {{
      try {{ localStorage.setItem('openplaytest-lang', currentLang); }} catch (e) {{}}
    }}
    syncDynamicLabels();
    updateFilters();
  }}

  if (langBtn) {{
    langBtn.addEventListener('click', function() {{
      applyLang(currentLang === 'zh' ? 'en' : 'zh', true);
    }});
  }}

  document.querySelectorAll('#status-filters .pill-btn').forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      document.querySelectorAll('#status-filters .pill-btn').forEach(function(b) {{ b.classList.remove('active'); }});
      btn.classList.add('active');
      activeStatus = btn.dataset.status;
      updateFilters();
    }});
  }});

  document.querySelectorAll('#sev-filters .pill-btn').forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      document.querySelectorAll('#sev-filters .pill-btn').forEach(function(b) {{ b.classList.remove('active'); }});
      btn.classList.add('active');
      activeSev = btn.dataset.sev;
      updateFilters();
    }});
  }});

  searchInput.addEventListener('input', updateFilters);
  applyLang(detectInitialLang(), false);
}})();
</script>
</body>
</html>
"""


def generate_diff_html(
    diff: RunDiffResult, output_path: str | Path, *, title: str = "OpenPlaytest Regression Diff"
) -> Path:
    """Write the self-contained interactive HTML regression diff dashboard."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_diff_html(diff, title=title), encoding="utf-8")
    return path
