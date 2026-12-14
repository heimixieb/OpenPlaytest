"""Generate JSON, Markdown, and interactive HTML dashboard reports for OpenPlaytest."""

from __future__ import annotations

import base64
import json
import math
import os
import re
import tempfile
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from openplaytest.config import ReportConfig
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
from openplaytest.types import Finding, PatrolResult, Severity, ensure_dir

_ERROR_LINE_RE = re.compile(
    r"(Traceback|AttributeError|Exception|FATAL|PANIC|\bERROR\b|rpc ignored|deadlock|save failed)",
    re.IGNORECASE,
)


_CSS = load_css("report.css")
_JS = load_asset("report.js")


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


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _safe_nonneg_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    return num if num >= 0 else None


def _resolve_verdict(result: PatrolResult) -> tuple[str, str, str, str]:
    raw_status = str(getattr(result, "status", "") or ("PASS" if result.ok else "FAIL")).strip().upper()
    verdict_map = {
        "PASS": ("PASS", "pass", "Passed", "通过"),
        "FAIL": ("FAIL", "fail", "Failed", "失败"),
        "INCONCLUSIVE": ("INCONCLUSIVE", "inconclusive", "Inconclusive", "结果未定"),
        "ABORTED": ("ABORTED", "aborted", "Aborted", "已中止"),
    }
    return verdict_map.get(
        raw_status,
        ("PASS", "pass", "Passed", "通过") if result.ok else ("FAIL", "fail", "Failed", "失败"),
    )


def _step_status_info(step: Any) -> tuple[str, str, str]:
    is_soft_fail = bool(
        getattr(step, "soft_failed", False)
        or (isinstance(step.data, dict) and step.data.get("soft_failed"))
    )
    if is_soft_fail:
        return "soft-fail", "SOFT FAIL", "容错跳过"
    if step.ok:
        return "pass", "Passed", "通过"
    return "fail", "Failed", "失败"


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
    points: list[tuple[float, float]] = []
    for idx, item in enumerate(series or []):
        if not isinstance(item, dict) or value_key not in item:
            continue
        t_val = _safe_float(item.get("t", idx))
        v_val = _safe_float(item.get(value_key))
        if t_val is not None and v_val is not None:
            points.append((t_val, v_val))

    if not points:
        return (
            f'<div class="chart-box">'
            f'<div class="chart-header"><span class="chart-title"{zh_attr}>{escape(title)}</span>'
            f'<span class="chart-stats" data-zh="无采样">No samples</span></div>'
            f'<div class="chart-empty" data-zh="本次运行未记录时序采样数据。">'
            f"No time-series samples recorded in this run.</div>"
            f"</div>"
        )

    # Downsample very long series while preserving endpoints and anomalous points.
    if len(points) > 400:
        stride = max(1, len(points) // 240)
        sampled: list[tuple[float, float]] = []
        for idx, pt in enumerate(points):
            v = pt[1]
            is_anom = False
            if threshold is not None:
                is_anom = (v < threshold) if threshold_mode == "below" else (v >= threshold)
            if idx == 0 or idx == len(points) - 1 or idx % stride == 0 or is_anom:
                sampled.append(pt)
        points = sampled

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
    raw_subset = actions[-200:]
    raw_json = _json(raw_subset)
    if len(actions) > 200:
        raw_json = f"// Showing last 200 of {len(actions)} events (full trace in patrol_result.json)\n" + raw_json
    raw = escape(raw_json)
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


def _render_log_panel(title: str, lines: list[str], title_zh: str = "", *, max_lines: int = 30) -> str:
    if not lines:
        body = '<div class="log-empty" data-zh="时间窗口内无关联日志。">No correlated lines in window.</div>'
    else:
        shown = lines
        omitted = 0
        if len(lines) > max_lines:
            head = max_lines // 2
            tail = max_lines - head
            shown = [*lines[:head], *lines[-tail:]]
            omitted = len(lines) - max_lines
        rendered = []
        for idx, line in enumerate(shown):
            if omitted and idx == max_lines // 2:
                rendered.append(
                    f'<div class="log-line">… ({omitted} more lines in patrol_result.json) …</div>'
                )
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


def _render_triage_card(finding: Finding) -> str:
    triage = finding.meta.get("triage")
    if not isinstance(triage, dict):
        return ""
    root_cause = str(triage.get("suspected_root_cause") or "—")
    repro_sum = str(triage.get("repro_summary") or "—")
    fix = str(triage.get("suggested_fix") or "—")
    confidence = str(triage.get("confidence") or "medium").upper()
    model = str(triage.get("model") or "")
    model_tag = f'<span class="tag mono">{escape(model)}</span>' if model else ""
    return (
        '<details class="triage-card" open>'
        "<summary>"
        '<div class="triage-head-left">'
        '<span class="triage-warn-badge" data-zh="⚠ AI 推测 — 需开发者人工核实">'
        "⚠ AI Hypothesis — Requires Developer Verification</span>"
        f'<span class="tag mono" data-zh="置信度: {escape(confidence)}">Confidence: {escape(confidence)}</span>'
        f"{model_tag}"
        "</div>"
        '<span class="mono" style="font-size:0.72rem;color:var(--ink-muted)" data-zh="展开 / 收起分诊建议">Toggle AI Triage</span>'
        "</summary>"
        '<div class="triage-body">'
        '<div class="triage-field">'
        '<div class="triage-field-label" data-zh="疑似根因">Suspected Root Cause</div>'
        f'<div class="triage-field-text">{escape(root_cause)}</div>'
        "</div>"
        '<div class="triage-field">'
        '<div class="triage-field-label" data-zh="复现摘要">Reproduction Summary</div>'
        f'<div class="triage-field-text">{escape(repro_sum)}</div>'
        "</div>"
        '<div class="triage-field">'
        '<div class="triage-field-label" data-zh="修复建议">Suggested Fix</div>'
        f'<div class="triage-field-text">{escape(fix)}</div>'
        "</div>"
        "</div></details>"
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
            str(finding.meta.get("step", "")),
            finding.sample_message,
            " ".join(finding.client_context[:4]),
            " ".join(finding.server_context[:4]),
        ]
    )[:600]
    open_attr = " open" if open_default else ""
    evidence = _render_evidence(finding, output)
    logs_html = (
        '<div class="logs-grid">'
        f"{_render_log_panel('Client Context', finding.client_context, '客户端日志上下文')}"
        f"{_render_log_panel('Server Context', finding.server_context, '服务端日志上下文')}"
        "</div>"
    )
    repro_html = _format_repro_timeline(finding.repro_actions, started_ts)
    triage_html = _render_triage_card(finding)
    tags = []
    if finding.meta.get("step"):
        tags.append(f'<span class="tag step-tag">{escape(str(finding.meta["step"]))}</span>')
    sources = finding.meta.get("sources")
    if isinstance(sources, list) and len(sources) > 1:
        tags.append(f'<span class="tag">{escape(" + ".join(map(str, sources)))}</span>')
    if finding.meta.get("dashcam_shared"):
        tags.append('<span class="tag" data-zh="共用录像">Shared clip</span>')
    if finding.meta.get("dashcam_skipped"):
        tags.append('<span class="tag" data-zh="已达录像上限">Clip limit</span>')
    tags_html = "".join(tags)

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
        f"{tags_html}"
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
        f"{triage_html}"
        "</div></details>"
    )


def _run_metadata(result: PatrolResult) -> str:
    labels, hashes = [], []
    for name, value in result.build_meta.items():
        key = escape(name)
        val = escape(value)
        if name.startswith("sha256.") or len(value) > 40:
            hashes.append(f"<dt>{key}</dt><dd class='mono'>{val}</dd>")
        else:
            labels.append(f'<span class="meta-pill">{key} <strong class="mono">{val}</strong></span>')
    ignored = result.telemetry.get("ignored_events")
    if isinstance(ignored, dict):
        count = sum(_safe_nonneg_int(v) or 0 for v in ignored.values())
        labels.append(f'<span class="meta-pill" data-zh="已过滤 {count} 条">{count} ignored</span>')
    if hashes:
        labels.append(
            '<details class="build-details"><summary><span data-zh="构建指纹">Build fingerprints</span>'
            f' · {len(hashes)}</summary><dl>{"".join(hashes)}</dl></details>'
        )
    return "".join(labels)


def _html_report(result: PatrolResult, output: Path, markdown_summary: str) -> str:
    passed = sum(step.ok for step in result.steps)
    total_steps = len(result.steps)
    has_steps = total_steps > 0
    pass_pct = (passed / total_steps * 100.0) if has_steps else 0.0
    fail_pct = (100.0 - pass_pct) if has_steps else 0.0

    p0 = result.p0_count
    p1 = result.p1_count
    p2 = sum(1 for f in result.findings if f.severity == Severity.P2)
    info_cnt = sum(1 for f in result.findings if f.severity == Severity.INFO)
    total_occurrences = sum(f.count for f in result.findings)

    tel = result.telemetry if isinstance(result.telemetry, dict) else {}
    has_charts = bool(tel.get("fps_series") or tel.get("memory_series"))
    fps_min = _safe_float(tel.get("fps_min"))
    fps_avg = _safe_float(tel.get("fps_avg"))
    fps_max = _safe_float(tel.get("fps_max"))
    min_fps_thresh = _safe_float(tel.get("min_fps_threshold"))
    mem_base = _safe_float(tel.get("memory_baseline_mb"))
    mem_peak = _safe_float(tel.get("memory_peak_mb"))
    mem_growth_thresh = _safe_float(tel.get("memory_growth_threshold_mb"))
    frame_count_int = _safe_nonneg_int(tel.get("frame_count", 0))
    frame_count_display = str(frame_count_int) if frame_count_int is not None else "—"

    if fps_min is not None:
        fps_main = f"{fps_avg:.1f} FPS" if fps_avg is not None else f"{fps_min:.1f} FPS"
        fps_sub = f"min {fps_min:.1f} · max {fps_max:.1f}" if fps_max is not None else ""
        fps_sub_zh = f"最低 {fps_min:.1f} · 最高 {fps_max:.1f}" if fps_max is not None else ""
        fps_warn = min_fps_thresh is not None and fps_min < min_fps_thresh
        fps_badge = (
            '<span class="sev-chip p1" data-zh="帧率骤降">FPS Dip</span>'
            if fps_warn
            else '<span class="sev-chip ok" data-zh="健康">Healthy</span>'
        )
    else:
        fps_main, fps_sub, fps_sub_zh, fps_badge = "—", "No FPS samples", "无帧率采样", ""

    if mem_base is not None and mem_peak is not None:
        delta = mem_peak - mem_base
        mem_main = f"{mem_peak:.0f} MB"
        mem_sub = f"baseline {mem_base:.0f} MB · +{delta:.0f} MB peak delta"
        mem_sub_zh = f"基线 {mem_base:.0f} MB · 峰值增量 +{delta:.0f} MB"
        mem_warn = mem_growth_thresh is not None and delta >= mem_growth_thresh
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
        threshold=min_fps_thresh,
        threshold_mode="below",
        threshold_label=f"min {min_fps_thresh:.0f} FPS" if min_fps_thresh is not None else "",
        threshold_label_zh=f"下限 {min_fps_thresh:.0f} FPS" if min_fps_thresh is not None else "",
        title_zh="帧率曲线 (FPS)",
    )
    mem_thresh_abs = (
        mem_base + mem_growth_thresh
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
        st_cls, _st_en, _st_zh = _step_status_info(step)
        is_soft_fail = st_cls == "soft-fail"
        pct = max(4.0, min(100.0, (step.elapsed_sec / max(max_step_sec, 0.001)) * 100.0))
        sub = step.detail or str(step.data.get("detail", "")) if isinstance(step.data, dict) else step.detail
        sub_html = f'<div class="step-detail mono">{escape(sub)}</div>' if sub else ""
        soft_badge = (
            '<span class="soft-fail-badge" data-zh="容错跳过">SOFT FAIL</span>'
            if is_soft_fail
            else ""
        )
        step_rows.append(
            f'<div class="step-row">'
            f'<span class="step-idx mono num">#{idx}</span>'
            f'<div class="step-name-wrap">'
            f'<div class="step-name"><span class="dot {st_cls}"></span>{escape(step.name)}{soft_badge}</div>'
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

    canonical_status, verdict_cls, verdict_label, verdict_label_zh = _resolve_verdict(result)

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
    elif canonical_status == "PASS":
        findings_section_body = (
            f'<div class="empty-state">{_SHIELD_OK_SVG}'
            '<h3 data-zh="零缺陷记录">Zero Findings Recorded</h3>'
            '<p data-zh="本次通过的巡检未记录任何客户端日志、服务端日志、视觉异常或性能缺陷。">'
            "No client log, server log, visual glitch, stuck, or performance findings were recorded in this passing run.</p></div>"
        )
    else:
        findings_section_body = (
            '<div class="empty-state">'
            f'<h3 data-zh="已记录 0 项缺陷（运行状态：{escape(verdict_label_zh)}）">'
            f"Zero Findings Recorded (Run Status: {escape(verdict_label)})</h3>"
            '<p data-zh="当前未记录黑匣子或哨兵缺陷，但本次运行未达到 PASS，请结合上方运行状态与步骤执行链路排查原因。">'
            "No blackbox or sentinel findings were recorded, but the run did not finish with PASS; "
            "inspect the run status and step execution trace above.</p></div>"
        )

    steps_chip_cls = "ok" if (has_steps and passed == total_steps) else ("p0" if has_steps else "p2")
    steps_chip_text = f"{pass_pct:.0f}%" if has_steps else "—"
    steps_chip_zh = f"{pass_pct:.0f}%" if has_steps else "无数据"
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
        {_run_metadata(result)}
        <span class="meta-pill"><span data-zh="适配器">Adapter</span> <strong>{adapter}</strong></span>
        <span class="meta-pill"><span data-zh="决策引擎">Brain</span> <strong>{brain}</strong></span>
        <span class="meta-pill"><span data-zh="耗时">Duration</span> <strong class="mono num">{result.elapsed_sec:.2f}s</strong></span>
      </div>
    </div>
  </section>

  <section class="kpi-grid{' compact' if fps_min is None and mem_peak is None else ''}" aria-label="Key Metrics">
    <div class="kpi-card">
      <span class="kpi-label" data-zh="执行步骤">Steps Executed</span>
      <div class="kpi-value-row">
        <span class="kpi-value num">{passed}/{total_steps}</span>
        <span class="sev-chip {steps_chip_cls} num" data-zh="{steps_chip_zh}">{steps_chip_text}</span>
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
        <span class="kpi-sub num" data-zh="共发生 {total_occurrences} 次">{total_occurrences} occurrences</span>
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

  <section class="analytics-grid{'' if has_charts else ' compact'}" aria-label="Telemetry and Execution Trace">
    <div class="panel">
      <div class="panel-head">
        <h2 class="panel-title" data-zh="实时遥测时序">Live Telemetry Timeline</h2>
        <span class="panel-meta mono num" data-zh="已采样 {escape(frame_count_display, quote=True)} 帧">{escape(frame_count_display)} frames sampled</span>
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
    return " ".join(value.split()).replace("|", r"\|")


def _markdown_report(result: PatrolResult) -> str:
    canonical_status, _cls, status_label, _zh = _resolve_verdict(result)
    passed = sum(step.ok for step in result.steps)
    lines = [
        f"# Patrol report — {_markdown_text(result.run_id)}",
        "",
        f"**{status_label} ({canonical_status})** · {result.elapsed_sec:.2f} s · {passed}/{len(result.steps)} steps passed",
        "",
        *(["## Build", "", *(
            f"- **{_markdown_text(escape(key))}** — {_markdown_text(escape(value))}"
            for key, value in result.build_meta.items()
        ), ""] if result.build_meta else []),
        "## Steps",
        "",
        "| Step | Status | Elapsed | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for step in result.steps:
        _st_cls, step_status, _st_zh = _step_status_info(step)
        name, detail = _markdown_text(step.name), _markdown_text(step.detail)
        lines.append(f"| {name} | {step_status} | {step.elapsed_sec:.2f} s | {detail} |")
    lines.extend(("", "## Findings", ""))
    if not result.findings:
        lines.append("No findings recorded.")
    for finding in result.findings:
        title = _markdown_text(finding.title)
        message = _markdown_text(finding.sample_message)
        step_name = finding.meta.get("step")
        where = f" · {_markdown_text(escape(str(step_name)))}" if step_name else ""
        lines.append(f"- **{finding.severity.value} · {title}** (×{finding.count}){where} — {message}")
        if finding.meta.get("stage") in ("start_runner", "connect_adapter") and finding.server_context:
            lines.extend(("", "  Server log tail", ""))
            lines.extend("      " + " ".join(line.split()) for line in finding.server_context[-10:])
            lines.append("")
    if result.telemetry:
        lines.extend(("", "## Telemetry", ""))
        for key, value in result.telemetry.items():
            if key in {"fps_series", "memory_series"}:
                continue
            lines.append(f"- **{_markdown_text(str(key))}** — {_markdown_text(_json(value))}")
    return "\n".join(lines) + "\n"


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, _json(payload) + "\n")


def _atomic_text(path: Path, content: str) -> None:
    """Publish complete files even when readers poll during a patrol."""
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".patrol-", delete=False
    )
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class ReportGenerator:
    def __init__(self, cfg: ReportConfig) -> None:
        self.cfg = cfg

    def checkpoint(self, result: PatrolResult) -> None:
        if self.cfg.checkpoint_after_step and self.cfg.generate_json:
            payload = result.to_dict()
            payload.update(ok=False, status="INCONCLUSIVE", partial=True)
            _atomic_json(Path(result.output_dir) / "patrol_result.json", payload)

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
        if "markdown" in files:
            _atomic_text(files["markdown"], md)
        if "html" in files:
            _atomic_text(files["html"], _html_report(result, output, md))
        # The final JSON commits the run only after all requested reports exist.
        if "json" in files:
            payload = result.to_dict()
            payload["report_paths"] = {**result.report_paths, **paths}
            _atomic_json(files["json"], payload)
        return paths
