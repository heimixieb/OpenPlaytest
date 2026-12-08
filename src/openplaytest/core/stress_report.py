"""Self-contained interactive HTML dashboard generator for multi-client stress runs."""

from __future__ import annotations

import json
import math
import os
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from openplaytest.core.report_assets import (
    LOGO_SVG as _LOGO_SVG,
)
from openplaytest.core.report_assets import (
    SHIELD_OK_SVG as _SHIELD_OK_SVG,
)
from openplaytest.core.report_assets import (
    load_asset,
    load_css,
)
from openplaytest.types import Finding, Severity

_STRESS_CSS = load_css("stress_report.css")
_STRESS_JS = load_asset("stress_report.js")


def _safe_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _rel_href(target: str, base_dir: Path) -> str:
    resolved_target = Path(target).resolve()
    try:
        rel = os.path.relpath(resolved_target, base_dir.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_uri()
    return quote(rel, safe="/:@-._~")


def _render_latency_svg(slots: list[Any]) -> str:
    width, height = 520, 156
    pad_l, pad_r, pad_t, pad_b = 46, 16, 24, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    max_sec = max((_safe_float(slot.elapsed_sec, 0.0) for slot in slots), default=1.0)
    max_sec = max(max_sec, 0.1)
    n = max(len(slots), 1)
    slot_w = plot_w / n
    bar_w = min(46.0, slot_w * 0.56)

    bars: list[str] = []
    for idx, slot in enumerate(slots):
        val = max(0.0, _safe_float(slot.elapsed_sec, 0.0))
        bh = max(3.0, (val / max_sec) * plot_h)
        cx = pad_l + (idx + 0.5) * slot_w
        x = cx - bar_w / 2
        y = pad_t + plot_h - bh
        fill = "var(--ok)" if slot.ok else "var(--p0)"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
            f'rx="5" fill="{fill}" fill-opacity="0.86"/>'
            f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" '
            f'fill="var(--ink-secondary)" font-size="10" font-family="var(--font-mono)">'
            f"{val:.2f}s</text>"
            f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" '
            f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">'
            f"C{slot.client_id}</text>"
        )

    grid = (
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{width - pad_r}" y2="{pad_t}" '
        f'stroke="var(--border)" stroke-dasharray="3 3"/>'
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" '
        f'stroke="var(--border-strong)"/>'
        f'<text x="{pad_l - 6}" y="{pad_t + 4}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">{max_sec:.2f}s</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h + 3}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">0s</text>'
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Client slot latency chart">{grid}{"".join(bars)}</svg>'
    )


def _render_findings_dist_svg(slots: list[Any]) -> str:
    width, height = 520, 156
    pad_l, pad_r, pad_t, pad_b = 46, 16, 24, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    max_cnt = max((int(slot.findings_count) for slot in slots), default=1)
    max_cnt = max(max_cnt, 1)
    n = max(len(slots), 1)
    slot_w = plot_w / n
    bar_w = min(46.0, slot_w * 0.56)

    bars: list[str] = []
    for idx, slot in enumerate(slots):
        cnt = int(slot.findings_count)
        bh = 3.0 if cnt == 0 else max(6.0, (cnt / max_cnt) * plot_h)
        cx = pad_l + (idx + 0.5) * slot_w
        x = cx - bar_w / 2
        y = pad_t + plot_h - bh
        if slot.p0_count:
            fill = "var(--p0)"
        elif slot.p1_count:
            fill = "var(--p1)"
        elif cnt > 0:
            fill = "var(--p2)"
        else:
            fill = "var(--ok)"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
            f'rx="5" fill="{fill}" fill-opacity="0.86"/>'
            f'<text x="{cx:.1f}" y="{y - 4:.1f}" text-anchor="middle" '
            f'fill="var(--ink-secondary)" font-size="10" font-family="var(--font-mono)">'
            f"{cnt}</text>"
            f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" '
            f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">'
            f"C{slot.client_id}</text>"
        )

    grid = (
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{width - pad_r}" y2="{pad_t}" '
        f'stroke="var(--border)" stroke-dasharray="3 3"/>'
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" '
        f'stroke="var(--border-strong)"/>'
        f'<text x="{pad_l - 6}" y="{pad_t + 4}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">{max_cnt}</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h + 3}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">0</text>'
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Client findings distribution chart">{grid}{"".join(bars)}</svg>'
    )


def _render_finding_card(finding: Finding, open_default: bool = False) -> str:
    sev = finding.severity.value
    sev_cls = sev.lower()
    raw_clients = finding.meta.get("client_ids", []) if isinstance(finding.meta, dict) else []
    client_ids = [str(cid) for cid in raw_clients]
    client_chips = "".join(f'<span class="client-chip mono">C{escape(cid)}</span>' for cid in client_ids)
    search_blob = " ".join(
        [
            finding.title,
            finding.category.value,
            finding.source,
            finding.sample_message[:400],
            " ".join(finding.client_context[:8])[:600],
            " ".join(finding.server_context[:8])[:600],
        ]
    )[:2048]
    open_attr = " open" if open_default else ""
    client_ctx = "\n".join(finding.client_context) if finding.client_context else "(no client logs)"
    server_ctx = "\n".join(finding.server_context) if finding.server_context else "(no server logs)"
    return (
        f'<details class="finding" data-severity="{escape(sev, quote=True)}" '
        f'data-clients="{escape(",".join(client_ids), quote=True)}" '
        f'data-search="{escape(search_blob, quote=True)}"{open_attr}>'
        "<summary>"
        '<div class="finding-left">'
        f'<span class="badge {sev_cls}">{escape(sev)}</span>'
        f'<span class="finding-title">{escape(finding.title)}</span>'
        f'<span class="tag">{escape(finding.category.value)}</span>'
        f'<span class="tag">{escape(finding.source)}</span>'
        f"{client_chips}"
        "</div>"
        '<div class="finding-right mono num">'
        f"<span>×{finding.count}</span>"
        f'<span class="tag">{escape(finding.fingerprint[:10])}</span>'
        "</div>"
        "</summary>"
        '<div class="finding-body">'
        f'<div class="diag-callout mono">{escape(finding.sample_message or "—")}</div>'
        '<div class="logs-grid">'
        '<div class="log-box"><div class="log-box-title" data-zh="客户端上下文">Client Context</div>'
        f"<pre>{escape(client_ctx)}</pre></div>"
        '<div class="log-box"><div class="log-box-title" data-zh="服务端上下文">Server Context</div>'
        f"<pre>{escape(server_ctx)}</pre></div>"
        "</div>"
        "</div></details>"
    )


def render_stress_html(result: Any, output_dir: Path, markdown_summary: str) -> str:
    """Render a self-contained interactive HTML dashboard for a StressResult."""
    status_cls = "pass" if result.ok else "fail"
    status_label = "Passed" if result.ok else "Attention Required"
    status_label_zh = "全部通过" if result.ok else "存在异常"
    slots = list(result.slots)
    findings: list[Finding] = list(result.aggregated_findings)
    avg_elapsed = (
        sum(float(slot.elapsed_sec) for slot in slots) / len(slots) if slots else 0.0
    )
    max_elapsed = max((float(slot.elapsed_sec) for slot in slots), default=1.0) or 1.0
    p2_count = sum(1 for f in findings if f.severity == Severity.P2)
    total_occ = sum(f.count for f in findings)

    slot_rows: list[str] = []
    for slot in slots:
        slot_cls = "pass" if slot.ok else "fail"
        slot_label = "PASS" if slot.ok else "FAIL"
        slot_label_zh = "通过" if slot.ok else "失败"
        pct = min(100.0, max(4.0, (float(slot.elapsed_sec) / max_elapsed) * 100.0))
        report_link = "—"
        if slot.patrol_result and slot.patrol_result.report_paths.get("html"):
            href = escape(_rel_href(slot.patrol_result.report_paths["html"], output_dir), quote=True)
            report_link = f'<a class="link-pill" href="{href}" data-zh="查看报告">Open Report</a>'
        err_text = escape(slot.error) if slot.error else '<span style="color:var(--ink-muted)">—</span>'
        role_name = str(getattr(slot, "role", "default") or "default")
        brain_tag = str(getattr(slot, "brain_name", "") or "")
        role_cell = f'<span class="role-pill mono">{escape(role_name)}</span>'
        if brain_tag:
            role_cell += f' <span class="mono" style="font-size:0.7rem;color:var(--ink-muted)">{escape(brain_tag)}</span>'
        slot_rows.append(
            "<tr>"
            f'<td class="mono"><strong data-zh="客户端 #{slot.client_id}">Client #{slot.client_id}</strong></td>'
            f"<td>{role_cell}</td>"
            f'<td class="mono num">127.0.0.1:{slot.port}</td>'
            f'<td><span class="badge {slot_cls}" data-zh="{slot_label_zh}">{slot_label}</span></td>'
            f'<td class="mono num">{slot.steps_passed}/{slot.steps_total}</td>'
            f'<td class="mono num">{slot.findings_count} '
            f'<span style="color:var(--ink-muted)">(P0:{slot.p0_count} P1:{slot.p1_count})</span></td>'
            f'<td class="mono num"><span class="bar-track">'
            f'<span class="bar-fill {slot_cls}" style="width:{pct:.1f}%"></span></span>'
            f"{slot.elapsed_sec:.2f}s</td>"
            f"<td>{err_text}</td>"
            f"<td>{report_link}</td>"
            "</tr>"
        )

    client_filter_btns = [
        '<button type="button" class="chip-btn active" data-client-filter="ALL" data-zh="全部客户端">All Clients</button>'
    ]
    for slot in slots:
        client_filter_btns.append(
            f'<button type="button" class="chip-btn mono" data-client-filter="{slot.client_id}">'
            f"C{slot.client_id}</button>"
        )

    if findings:
        cards_html = "".join(
            _render_finding_card(finding, open_default=(idx == 0))
            for idx, finding in enumerate(findings)
        )
        findings_section = (
            '<div class="toolbar">'
            '<input id="finding-search" class="search-input" type="search" '
            'placeholder="Filter by title, error, category, or log line..." '
            'data-zh-placeholder="按标题、报错、分类或日志内容筛选...">'
            '<div class="filter-group">'
            '<button type="button" class="chip-btn active" data-sev-filter="ALL" data-zh="全部">All</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P0">P0</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P1">P1</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P2">P2</button>'
            "</div>"
            f'<div class="filter-group">{"".join(client_filter_btns)}</div>'
            "</div>"
            f'<div class="finding-list">{cards_html}</div>'
        )
    elif result.ok:
        findings_section = (
            '<div class="empty-state">'
            f"{_SHIELD_OK_SVG}"
            '<h3 data-zh="零聚合缺陷">Zero Aggregated Findings</h3>'
            '<p data-zh="所有并发客户端均顺利完成测试，未记录任何黑匣子或哨兵缺陷。">'
            "All concurrent playtest clients completed cleanly without recording any blackbox or sentinel faults.</p>"
            "</div>"
        )
    else:
        findings_section = (
            '<div class="empty-state">'
            '<h3 data-zh="已记录 0 项聚合缺陷（存在失败槽位）">Zero Aggregated Findings (Slot Failures Present)</h3>'
            '<p data-zh="当前未汇总到黑匣子或哨兵缺陷，但部分并发客户端槽位未通过，请检查上方客户端槽位矩阵中的错误信息。">'
            "No blackbox or sentinel findings were aggregated, but one or more client slots failed; "
            "inspect the Client Slots Matrix above for slot errors.</p>"
            "</div>"
        )

    sync_events = list(getattr(result, "sync_events", []) or [])
    sync_section = ""
    if sync_events:
        sync_rows: list[str] = []
        for ev in sync_events:
            ev_sec = float(ev.get("elapsed_sec", 0.0))
            ev_sig = str(ev.get("name") or ev.get("signal") or "")
            ev_sender = str(ev.get("sender") or "")
            ev_role = str(ev.get("role") or "default")
            payload = ev.get("payload") or {}
            payload_str = json.dumps(payload, ensure_ascii=False) if payload else "{}"
            sync_rows.append(
                '<div class="sync-item">'
                f'<span class="sync-time mono num">+{ev_sec:.2f}s</span>'
                f'<span><span class="role-pill mono">{escape(ev_role)}</span> '
                f'<span class="mono" style="font-size:0.74rem;color:var(--ink-muted)">{escape(ev_sender)}</span></span>'
                f'<span class="sync-signal mono">{escape(ev_sig)}</span>'
                f'<span class="sync-payload mono">{escape(payload_str)}</span>'
                "</div>"
            )
        sync_section = (
            '<section class="section-card" id="sync-timeline-section">'
            '<div class="section-head">'
            "<div>"
            '<h2 class="section-title" data-zh="跨客户端同步信号时间线">Cross-Client Sync Signal Timeline</h2>'
            '<p class="section-sub" data-zh="多角色协同测试中通过 SyncCoordinator 广播的实时信号与负载">'
            "Real-time signals and JSON payloads exchanged via SyncCoordinator during cooperative playtesting</p>"
            "</div>"
            f'<span class="section-sub mono" data-zh="共 {len(sync_events)} 条信号">{len(sync_events)} signal(s)</span>'
            "</div>"
            f'<div class="sync-timeline">{"".join(sync_rows)}</div>'
            "</section>"
        )

    kpi_pass_cls = "ok" if result.clients_passed == result.clients_total else "bad"
    kpi_p0_cls = "bad" if result.p0_count else ("warn" if result.p1_count else "ok")
    safe_md_json = escape(markdown_summary)
    title_text = escape(f"{result.project_name} · Multi-Client Stress Report")

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_text}</title>
<style>{_STRESS_CSS}</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      {_LOGO_SVG}
      <span class="brand-title">OpenPlaytest</span>
      <span class="brand-sub" data-zh="多端并发压测">Multi-Client Stress</span>
    </div>
    <div class="top-actions">
      <span class="status-pill {status_cls}"><span class="status-dot"></span><span data-zh="{status_label_zh}">{status_label}</span></span>
      <button type="button" class="btn" id="copy-md-btn">Copy Markdown</button>
      <button type="button" class="btn" id="lang-toggle" aria-label="切换为简体中文">中文</button>
      <button type="button" class="btn" id="theme-toggle">Light Mode</button>
    </div>
  </div>
</header>

<main class="wrap">
  <section class="hero">
    <div class="hero-head">
      <div>
        <h1 class="hero-title">{escape(result.project_name)}</h1>
        <div class="hero-meta mono">
          <span data-zh="运行: {escape(result.run_id)}">Run: {escape(result.run_id)}</span>
          <span data-zh="总耗时: {result.elapsed_sec:.2f}s">Wall Time: {result.elapsed_sec:.2f}s</span>
          <span data-zh="平均单端: {avg_elapsed:.2f}s">Avg Client: {avg_elapsed:.2f}s</span>
        </div>
      </div>
    </div>
    <div class="kpi-grid">
      <div class="kpi">
        <span class="kpi-label" data-zh="通过客户端">Clients Passed</span>
        <span class="kpi-val num {kpi_pass_cls}">{result.clients_passed}/{result.clients_total}</span>
        <span class="kpi-sub" data-zh="并发同步槽位">Concurrent synchronized slots</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="聚合去重缺陷">Aggregated Findings</span>
        <span class="kpi-val num">{len(findings)}</span>
        <span class="kpi-sub" data-zh="跨客户端累计出现 {total_occ} 次">{total_occ} total occurrences across clients</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="严重级别分布">Severity Breakdown</span>
        <span class="kpi-val num {kpi_p0_cls}">P0:{result.p0_count} · P1:{result.p1_count}</span>
        <span class="kpi-sub" data-zh="P2: {p2_count} · 按指纹跨端去重">P2: {p2_count} · Deduplicated by fingerprint</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="总计耗时">Wall-Clock Elapsed</span>
        <span class="kpi-val num">{result.elapsed_sec:.2f}s</span>
        <span class="kpi-sub" data-zh="单端平均耗时 {avg_elapsed:.2f}s">Mean slot runtime {avg_elapsed:.2f}s</span>
      </div>
    </div>
  </section>

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="并发遥测分析">Concurrency Telemetry</h2>
        <p class="section-sub" data-zh="各客户端执行耗时与缺陷分布">Per-client execution latency and finding distribution</p>
      </div>
    </div>
    <div class="chart-grid">
      <div class="chart-box">
        <div class="chart-title"><span data-zh="槽位执行耗时">Slot Execution Time</span><span class="mono" data-zh="秒">seconds</span></div>
        {_render_latency_svg(slots)}
      </div>
      <div class="chart-box">
        <div class="chart-title"><span data-zh="各端缺陷数量">Findings per Client</span><span class="mono" data-zh="去重数量">unique count</span></div>
        {_render_findings_dist_svg(slots)}
      </div>
    </div>
  </section>

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="并发客户端槽位矩阵">Client Slots Matrix</h2>
        <p class="section-sub" data-zh="独立端口、令牌、日志及单端巡检看板">Isolated ports, tokens, logs, and individual dashboard reports</p>
      </div>
    </div>
    <div class="slots-table-wrap">
      <table class="slots-table">
        <thead>
          <tr>
            <th data-zh="客户端">Client</th>
            <th data-zh="角色 / 大脑">Role</th>
            <th data-zh="通信端口">Endpoint</th>
            <th data-zh="状态">Status</th>
            <th data-zh="步骤">Steps</th>
            <th data-zh="缺陷">Findings</th>
            <th data-zh="耗时">Latency</th>
            <th data-zh="异常">Error</th>
            <th data-zh="报告">Report</th>
          </tr>
        </thead>
        <tbody>{"".join(slot_rows)}</tbody>
      </table>
    </div>
  </section>

  {sync_section}

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="跨端聚合缺陷列表">Aggregated Cross-Client Findings</h2>
        <p class="section-sub" data-zh="跨所有槽位去重并标注受影响客户端">Deduplicated across all slots with affected client attribution</p>
      </div>
      <span id="visible-findings-count" class="section-sub mono"></span>
    </div>
    {findings_section}
  </section>
</main>

<script type="text/plain" id="md-source">{safe_md_json}</script>
<script>{_STRESS_JS}</script>
</body>
</html>
"""


def write_stress_html(result: Any, output_dir: Path, markdown_summary: str) -> Path:
    """Write stress_report.html into output_dir and return its Path."""
    path = output_dir / "stress_report.html"
    path.write_text(render_stress_html(result, output_dir, markdown_summary), encoding="utf-8")
    return path
