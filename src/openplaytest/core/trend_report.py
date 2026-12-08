"""Self-contained interactive Observatory HTML dashboard for cross-build playtest trends."""

from __future__ import annotations

import math
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from openplaytest.core.report_assets import (
    LOGO_SVG as _LOGO_SVG,
)
from openplaytest.core.report_assets import (
    load_asset,
    load_css,
)

if TYPE_CHECKING:
    from openplaytest.core.trend import TrendReport


_TREND_CSS = load_css("trend_report.css")
_TREND_JS = load_asset("trend_report.js")


def _safe_float(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        num = float(v)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _render_line_svg(
    labels: list[str],
    values: list[float | None],
    *,
    stroke: str,
    grad_id: str,
    unit: str,
    aria_label: str,
) -> str:
    valid: list[tuple[int, float]] = []
    for idx, v in enumerate(values):
        fv = _safe_float(v)
        if fv is not None:
            valid.append((idx, fv))
    if not valid:
        return (
            '<div class="empty-state" data-zh="当前窗口内暂无该指标采样数据。">'
            "No numeric samples recorded in this window.</div>"
        )
    width, height = 540, 200
    pad_l, pad_r, pad_t, pad_b = 46, 16, 18, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    vals = [v for _, v in valid]
    lo = min(vals)
    hi = max(vals)
    if abs(hi - lo) < 1e-6:
        lo = max(0.0, lo - 5.0)
        hi = hi + 5.0
    span = max(hi - lo, 1e-6)
    n = max(1, len(values) - 1)

    coords = [
        (
            pad_l + (idx / n) * plot_w if len(values) > 1 else pad_l + plot_w / 2.0,
            pad_t + plot_h * (1.0 - (v - lo) / span),
            v,
            labels[idx] if idx < len(labels) else f"#{idx + 1}",
        )
        for idx, v in valid
    ]
    pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in coords)
    area_pts = (
        f"{coords[0][0]:.1f},{pad_t + plot_h:.1f} {pts_str} "
        f"{coords[-1][0]:.1f},{pad_t + plot_h:.1f}"
    )

    parts = [
        f'<svg class="svg-chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(aria_label, quote=True)}">',
        "<defs>",
        f'<linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">',
        f'<stop offset="0%" stop-color="{stroke}" stop-opacity="0.28"/>',
        f'<stop offset="100%" stop-color="{stroke}" stop-opacity="0.0"/>',
        "</linearGradient></defs>",
    ]
    for frac in (0.0, 0.5, 1.0):
        y = pad_t + plot_h * (1.0 - frac)
        val = lo + span * frac
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
            'stroke="var(--border)" stroke-dasharray="3 3" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'fill="var(--ink-muted)" font-size="10" class="mono">{val:.1f}</text>'
        )
    parts.append(f'<polygon points="{area_pts}" fill="url(#{grad_id})"/>')
    parts.append(
        f'<polyline points="{pts_str}" fill="none" stroke="{stroke}" '
        'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
    )
    for x, y, v, lbl in coords:
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.4" fill="{stroke}" '
            f'stroke="var(--bg-card)" stroke-width="1.5">'
            f"<title>{escape(lbl)}: {v:.2f} {escape(unit)}</title></circle>"
        )
    if labels:
        parts.append(
            f'<text x="{pad_l}" y="{height - 8}" fill="var(--ink-muted)" font-size="10" class="mono">'
            f"{escape(labels[0][:14])}</text>"
        )
        if len(labels) > 1:
            parts.append(
                f'<text x="{width - pad_r}" y="{height - 8}" text-anchor="end" '
                f'fill="var(--ink-muted)" font-size="10" class="mono">{escape(labels[-1][:14])}</text>'
            )
    parts.append("</svg>")
    return "".join(parts)


def _render_findings_bars_svg(report: TrendReport) -> str:
    points = report.points
    if not points:
        return '<div class="empty-state" data-zh="暂无历史运行记录。">No historical runs found.</div>'
    width, height = 540, 200
    pad_l, pad_r, pad_t, pad_b = 38, 16, 18, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    totals = [p.p0_count + p.p1_count + p.p2_count for p in points]
    max_val = max(1, *totals)
    step_w = plot_w / max(1, len(points))
    bar_w = min(26.0, max(1.5, step_w * 0.72))

    parts = [
        f'<svg class="svg-chart" viewBox="0 0 {width} {height}" role="img" aria-label="Findings trend across runs">'
    ]
    for frac in (0.0, 0.5, 1.0):
        y = pad_t + plot_h * (1.0 - frac)
        val = int(round(max_val * frac))
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
            'stroke="var(--border)" stroke-dasharray="3 3" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'fill="var(--ink-muted)" font-size="10" class="mono">{val}</text>'
        )
    for idx, p in enumerate(points):
        x = pad_l + idx * step_w + (step_w - bar_w) / 2.0
        y_cursor = pad_t + plot_h
        for count, color in (
            (p.p0_count, "#f43f5e"),
            (p.p1_count, "#f59e0b"),
            (p.p2_count, "#60a5fa"),
        ):
            if count <= 0:
                continue
            bh = (count / max_val) * plot_h
            y_cursor -= bh
            parts.append(
                f'<rect x="{x:.1f}" y="{y_cursor:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                f'rx="2" fill="{color}"><title>{escape(p.run_id)}: P0={p.p0_count} P1={p.p1_count} P2={p.p2_count}</title></rect>'
            )
    parts.append(
        f'<text x="{pad_l}" y="{height - 8}" fill="var(--ink-muted)" font-size="10" class="mono">'
        f"{escape(points[0].run_id[:14])}</text>"
    )
    if len(points) > 1:
        parts.append(
            f'<text x="{width - pad_r}" y="{height - 8}" text-anchor="end" '
            f'fill="var(--ink-muted)" font-size="10" class="mono">{escape(points[-1].run_id[:14])}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def render_trend_html(
    report: TrendReport,
    *,
    title: str = "OpenPlaytest Cross-Build Trend",
    quarantined_steps: set[str] | None = None,
) -> str:
    """Render a self-contained bilingual Observatory HTML trend dashboard."""
    from openplaytest.core.trend import render_trend_markdown

    qset = set(quarantined_steps or set())
    md_text = render_trend_markdown(report)
    md_escaped = escape(md_text, quote=False).replace("</script>", "<\\/script>")

    total = report.runs_analyzed
    sc = report.status_counts
    pass_n = int(sc.get("PASS", 0))
    fail_n = int(sc.get("FAIL", 0))
    inc_n = int(sc.get("INCONCLUSIVE", 0))
    abort_n = int(sc.get("ABORTED", 0))
    pass_rate = (pass_n / total * 100.0) if total else 0.0

    latest = report.points[-1] if report.points else None
    latest_fps = f"{latest.fps_avg:.1f} FPS" if (latest and latest.fps_avg is not None) else "—"
    latest_mem = (
        f"{latest.memory_peak_mb:.0f} MB"
        if (latest and latest.memory_peak_mb is not None)
        else "—"
    )
    latest_p0 = latest.p0_count if latest else 0
    latest_p1 = latest.p1_count if latest else 0

    def _pct(n: int) -> float:
        return (n / total * 100.0) if total else 0.0

    labels = [p.run_id for p in report.points]
    fps_svg = _render_line_svg(
        labels,
        [p.fps_avg for p in report.points],
        stroke="#38bdf8",
        grad_id="trend-fps",
        unit="FPS",
        aria_label="Average FPS trend",
    )
    mem_svg = _render_line_svg(
        labels,
        [p.memory_peak_mb for p in report.points],
        stroke="#10b981",
        grad_id="trend-mem",
        unit="MB",
        aria_label="Peak memory trend",
    )
    findings_svg = _render_findings_bars_svg(report)

    flaky_rows: list[str] = []
    for step in report.flaky_steps:
        dots = "".join(
            '<span class="dot-ok" title="PASS"></span>'
            if ok
            else '<span class="dot-fail" title="FAIL"></span>'
            for ok in step.recent_outcomes[-12:]
        )
        q_badge = (
            ' <span class="pill quarantined" data-zh="已隔离">QUARANTINED</span>'
            if step.name in qset
            else ""
        )
        flaky_rows.append(
            "<tr>"
            f'<td class="mono"><strong>{escape(step.name)}</strong>{q_badge}</td>'
            f'<td class="num mono">{step.failures}/{step.runs_seen}</td>'
            f'<td><span class="rate-wrap mono"><span class="rate-bar"><span class="rate-fill" style="width:{step.fail_rate * 100:.1f}%"></span></span>'
            f"{step.fail_rate * 100:.0f}%</span></td>"
            f'<td><span class="dot-strip">{dots}</span></td>'
            "</tr>"
        )
    flaky_body = (
        '<div class="table-wrap"><table class="trend-table"><thead><tr>'
        '<th data-zh="步骤名称">Step Name</th>'
        '<th class="num" data-zh="失败/总计">Fail / Runs</th>'
        '<th data-zh="波动失败率">Flaky Rate</th>'
        '<th data-zh="近期结果 (旧→新)">Recent Outcomes</th>'
        f"</tr></thead><tbody>{''.join(flaky_rows)}</tbody></table></div>"
        if flaky_rows
        else '<div class="empty-state" data-zh="当前窗口未检出偶发波动（Flaky）步骤。">'
        "No flaky steps detected in this run window.</div>"
    )

    run_rows: list[str] = []
    status_zh = {
        "PASS": "通过",
        "FAIL": "失败",
        "INCONCLUSIVE": "结果未定",
        "ABORTED": "已中止",
    }
    for p in reversed(report.points):
        raw_st = str(p.status or ("PASS" if p.ok else "FAIL")).strip().upper()
        st = raw_st if raw_st in status_zh else "UNKNOWN"
        cls = st.lower() if st in status_zh else "fail"
        st_zh = status_zh.get(st, "未知")
        fps_v = _safe_float(p.fps_avg)
        mem_v = _safe_float(p.memory_peak_mb)
        elapsed_v = _safe_float(p.elapsed_sec) or 0.0
        fps_str = f"{fps_v:.1f}" if fps_v is not None else "—"
        mem_str = f"{mem_v:.0f}" if mem_v is not None else "—"
        run_rows.append(
            f'<tr data-status="{escape(st, quote=True)}">'
            f'<td class="mono">{escape(p.run_id)}</td>'
            f'<td><span class="pill {cls}" data-zh="{escape(st_zh, quote=True)}">{escape(st)}</span></td>'
            f'<td class="num mono">{int(p.steps_passed)}/{int(p.steps_total)}</td>'
            f'<td class="num mono">{int(p.p0_count)} / {int(p.p1_count)} / {int(p.p2_count)}</td>'
            f'<td class="num mono">{fps_str}</td>'
            f'<td class="num mono">{mem_str}</td>'
            f'<td class="num mono">{elapsed_v:.2f}s</td>'
            "</tr>"
        )
    runs_body = (
        '<div class="table-wrap"><table class="trend-table"><thead><tr>'
        '<th data-zh="运行 ID">Run ID</th>'
        '<th data-zh="状态">Status</th>'
        '<th class="num" data-zh="步骤">Steps</th>'
        '<th class="num">P0 / P1 / P2</th>'
        '<th class="num">FPS avg</th>'
        '<th class="num" data-zh="峰值内存 (MB)">Mem Peak</th>'
        '<th class="num" data-zh="耗时">Elapsed</th>'
        f'</tr></thead><tbody id="runs-tbody">{"".join(run_rows)}</tbody></table></div>'
        if run_rows
        else '<div class="empty-state" data-zh="未发现历史 patrol_result.json。">No patrol_result.json runs found.</div>'
    )

    title_zh = "OpenPlaytest 跨版本趋势看板" if title == "OpenPlaytest Cross-Build Trend" else title
    rate_cls = "ok" if pass_rate >= 80.0 else ("warn" if pass_rate >= 50.0 else "danger")
    flaky_cls = "warn" if report.flaky_steps else "ok"
    latest_cls = "danger" if latest_p0 > 0 else ("warn" if latest_p1 > 0 else "ok")

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · OpenPlaytest</title>
<style>{_TREND_CSS}</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <div class="brand-mark">{_LOGO_SVG}</div>
      <div>
        <div class="brand-title">
          <span data-zh="{escape(title_zh, quote=True)}">{escape(title)}</span>
          <span class="pill {'pass' if pass_rate >= 80 else 'fail'}" data-zh="{total} 次构建分析">{total} runs analyzed</span>
        </div>
        <div class="brand-sub mono">{escape(report.source_dir)}</div>
      </div>
    </div>
    <div class="topbar-actions">
      <button type="button" class="btn" id="copy-md-btn">Copy Markdown</button>
      <button type="button" class="btn" id="lang-toggle">中文</button>
      <button type="button" class="btn" id="theme-toggle">Light Mode</button>
    </div>
  </div>
</header>

<main class="shell">
  <section class="kpi-grid" aria-label="Trend KPIs">
    <div class="kpi">
      <div class="kpi-label" data-zh="构建通过率">Pass Rate</div>
      <div class="kpi-value num {rate_cls}">{pass_rate:.1f}%</div>
      <div class="kpi-sub mono" data-zh="通过 {pass_n} / 共 {total} 次">{pass_n} / {total} passed</div>
    </div>
    <div class="kpi">
      <div class="kpi-label" data-zh="最新性能">Latest Perf</div>
      <div class="kpi-value num accent">{escape(latest_fps)}</div>
      <div class="kpi-sub mono" data-zh="峰值内存 {latest_mem}">Peak memory {escape(latest_mem)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label" data-zh="最新构建缺陷">Latest Findings</div>
      <div class="kpi-value num {latest_cls}">P0:{latest_p0} · P1:{latest_p1}</div>
      <div class="kpi-sub mono" data-zh="持续指纹 {len(report.persisting_fingerprints)} · 已修复 {len(report.resolved_since_first)}">Persisting {len(report.persisting_fingerprints)} · Resolved {len(report.resolved_since_first)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label" data-zh="偶发波动步骤">Flaky Steps</div>
      <div class="kpi-value num {flaky_cls}">{len(report.flaky_steps)}</div>
      <div class="kpi-sub mono" data-zh="已隔离 {len(qset)} 项">{len(qset)} quarantined</div>
    </div>
  </section>

  <section class="status-bar-wrap" aria-label="Run Status Distribution">
    <div class="status-bar-track">
      <div class="seg-pass" style="width:{_pct(pass_n):.1f}%"></div>
      <div class="seg-fail" style="width:{_pct(fail_n):.1f}%"></div>
      <div class="seg-inc" style="width:{_pct(inc_n):.1f}%"></div>
      <div class="seg-abort" style="width:{_pct(abort_n):.1f}%"></div>
    </div>
    <div class="status-legend mono">
      <span><span class="legend-dot seg-pass"></span><span data-zh="通过">PASS</span>: <strong>{pass_n}</strong></span>
      <span><span class="legend-dot seg-fail"></span><span data-zh="失败">FAIL</span>: <strong>{fail_n}</strong></span>
      <span><span class="legend-dot seg-inc"></span><span data-zh="结果未定">INCONCLUSIVE</span>: <strong>{inc_n}</strong></span>
      <span><span class="legend-dot seg-abort"></span><span data-zh="已中止">ABORTED</span>: <strong>{abort_n}</strong></span>
    </div>
  </section>

  <section class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="平均帧率趋势 (FPS)">Average FPS Trend</h2>
          <p class="panel-sub" data-zh="跨构建平均帧率走势">Cross-build average frame rate</p>
        </div>
      </div>
      {fps_svg}
    </div>
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="峰值内存趋势 (MB)">Peak Memory Trend (MB)</h2>
          <p class="panel-sub" data-zh="跨构建内存峰值走势">Cross-build memory peak</p>
        </div>
      </div>
      {mem_svg}
    </div>
  </section>

  <section class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="P0 / P1 / P2 缺陷堆叠趋势">Findings Trend (P0 / P1 / P2)</h2>
          <p class="panel-sub" data-zh="各构建缺陷严重级别分布">Defect counts per build</p>
        </div>
      </div>
      {findings_svg}
    </div>
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title" data-zh="Top Flaky 偶发步骤榜">Top Flaky Steps</h2>
          <p class="panel-sub" data-zh="窗口内同时出现通过与失败的步骤，支持导出 Quarantine 隔离清单">Steps with mixed pass/fail outcomes — exportable for CI quarantine</p>
        </div>
      </div>
      {flaky_body}
    </div>
  </section>

  <section class="panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title" data-zh="历史运行记录">Run History</h2>
        <p class="panel-sub" data-zh="按运行状态筛选历史构建产物">Filter analyzed builds by run status</p>
      </div>
      <div class="filter-group" id="run-status-filters">
        <button type="button" class="pill-btn active" data-status="ALL" data-zh="全部 ({total})">ALL ({total})</button>
        <button type="button" class="pill-btn" data-status="PASS" data-zh="通过 ({pass_n})">PASS ({pass_n})</button>
        <button type="button" class="pill-btn" data-status="FAIL" data-zh="失败 ({fail_n})">FAIL ({fail_n})</button>
        <button type="button" class="pill-btn" data-status="INCONCLUSIVE" data-zh="未定 ({inc_n})">INCONCLUSIVE ({inc_n})</button>
        <button type="button" class="pill-btn" data-status="ABORTED" data-zh="中止 ({abort_n})">ABORTED ({abort_n})</button>
      </div>
    </div>
    {runs_body}
  </section>

  <footer class="foot" data-zh="由 OpenPlaytest 跨版本趋势看板生成 · 零依赖离线单文件 HTML">Generated by OpenPlaytest Trend Dashboard · Zero-dependency self-contained HTML</footer>
</main>

<script id="trend-markdown-data" type="text/plain">{md_escaped}</script>
<script>{_TREND_JS}</script>
</body>
</html>
"""


def generate_trend_html(
    report: TrendReport,
    output_path: str | Path,
    *,
    title: str = "OpenPlaytest Cross-Build Trend",
    quarantined_steps: set[str] | None = None,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_trend_html(report, title=title, quarantined_steps=quarantined_steps),
        encoding="utf-8",
    )
    return path
