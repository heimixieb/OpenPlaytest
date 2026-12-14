"""Self-contained interactive HTML dashboard generator for regression diff comparisons."""

from __future__ import annotations

import base64
import io
import math
import os
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from openplaytest.core.path_safety import safe_read_image_bytes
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

if TYPE_CHECKING:
    from openplaytest.core.diff import DiffFinding, RunDiffResult, TelemetryDelta


_DIFF_CSS = load_css("diff_report.css")
_DIFF_JS = load_asset("diff_report.js")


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


_METRIC_ZH_MAP = {
    "Elapsed": "总耗时",
    "FPS avg": "平均帧率 (FPS)",
    "FPS min": "最低帧率 (FPS)",
    "FPS max": "最高帧率 (FPS)",
    "Memory peak": "峰值内存",
    "Memory baseline": "基线内存",
    "Steps passed": "通过步骤",
    "Clients passed": "通过客户端",
}
_UNIT_ZH_MAP = {"steps": "步骤", "clients": "客户端"}
_INTEGER_UNITS = frozenset({"steps", "clients"})


def _safe_finite(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _fmt_num(
    val: float | None,
    *,
    signed: bool = False,
    unit: str = "",
    as_int: bool | None = None,
) -> str:
    num = _safe_finite(val)
    if num is None:
        return "—"
    suffix = f" {unit}" if unit else ""
    want_int = (unit in _INTEGER_UNITS) if as_int is None else as_int
    if want_int and abs(num - round(num)) < 1e-6:
        return f"{int(round(num)):+d}{suffix}" if signed else f"{int(round(num))}{suffix}"
    return (f"{num:+.2f}" if signed else f"{num:.2f}") + suffix


def _render_telemetry_table(deltas: list[TelemetryDelta]) -> str:
    if not deltas:
        return (
            '<div class="empty-state">'
            '<p data-zh="这两次运行未记录数值型遥测指标。">'
            "No numeric telemetry metrics recorded in these runs.</p>"
            "</div>"
        )
    dir_zh_map = {"improved": "改善", "regressed": "退化", "neutral": "持平"}
    rows: list[str] = []
    for d in deltas:
        pct_num = _safe_finite(d.pct_change)
        pct_str = f"{pct_num:+.1f}%" if pct_num is not None else "—"
        bar_pct = min(100.0, abs(pct_num)) if pct_num is not None else 0.0
        delta_num = _safe_finite(d.delta)
        if bar_pct == 0.0 and delta_num:
            bar_pct = 18.0
        bar_cls = d.direction if d.direction in {"improved", "regressed"} else ""
        dir_zh = dir_zh_map.get(d.direction, d.direction)
        label_zh = _METRIC_ZH_MAP.get(d.label, d.label)
        label_zh_attr = f' data-zh="{escape(label_zh, quote=True)}"' if label_zh != d.label else ""
        unit_zh = _UNIT_ZH_MAP.get(d.unit, d.unit)
        is_int_unit = d.unit in _INTEGER_UNITS

        def _val_cell(
            val: float | None,
            *,
            unit: str = d.unit,
            zh_unit: str = unit_zh,
            as_int: bool = is_int_unit,
            signed: bool = False,
        ) -> str:
            en_text = _fmt_num(val, signed=signed, unit=unit, as_int=as_int)
            if zh_unit != unit and _safe_finite(val) is not None:
                zh_text = _fmt_num(val, signed=signed, unit=zh_unit, as_int=as_int)
                return f'<td class="num mono" data-zh="{escape(zh_text, quote=True)}">{escape(en_text)}</td>'
            return f'<td class="num mono">{escape(en_text)}</td>'

        rows.append(
            "<tr>"
            f"<td><strong{label_zh_attr}>{escape(d.label)}</strong></td>"
            f"{_val_cell(d.baseline)}"
            f"{_val_cell(d.candidate)}"
            f"{_val_cell(d.delta, signed=True)}"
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
    raw_status = str(finding.status or "").strip().lower()
    status = raw_status if raw_status in {"new", "fixed", "persisting"} else "unknown"
    badge_label = {"new": "+NEW", "fixed": "FIXED", "persisting": "PERSISTING"}.get(status, "UNKNOWN")
    badge_label_zh = {"new": "+新增", "fixed": "已修复", "persisting": "持续存在"}.get(status, "未知")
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
        f'<span class="diff-chip {escape(status, quote=True)}" data-zh="{escape(badge_label_zh, quote=True)}">{escape(badge_label)}</span>'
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


_MAX_EMBED_IMAGE_BYTES = 16 * 1024 * 1024
_MAX_TOTAL_EMBED_BYTES = 32 * 1024 * 1024


def _image_data_uri(
    path_str: str,
    *,
    max_width: int = 960,
    external_dir: Path | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
    cache: dict[tuple[str, int, str], str] | None = None,
    budget_state: list[int] | None = None,
) -> str:
    if not path_str:
        return ""
    candidate = Path(path_str)
    cache_key = (str(candidate), int(max_width), str(external_dir or ""))
    if cache is not None and cache_key in cache:
        return cache[cache_key]

    matched_root: Path | None = None
    if allowed_roots:
        for root in allowed_roots:
            try:
                raw, mime, resolved = safe_read_image_bytes(
                    candidate,
                    root=root,
                    max_bytes=_MAX_EMBED_IMAGE_BYTES,
                    allow_external=False,
                    reject_symlinks=True,
                )
                matched_root = root
                break
            except (ValueError, OSError):
                continue
        if matched_root is None:
            if cache is not None:
                cache[cache_key] = ""
            return ""
    else:
        try:
            raw, mime, resolved = safe_read_image_bytes(
                candidate,
                root=None,
                max_bytes=_MAX_EMBED_IMAGE_BYTES,
                allow_external=True,
                reject_symlinks=True,
            )
        except (ValueError, OSError):
            if cache is not None:
                cache[cache_key] = ""
            return ""

    if external_dir is not None:
        try:
            rel = Path(os.path.relpath(resolved, external_dir.resolve())).as_posix()
            result = quote(rel, safe="/")
        except ValueError:
            result = resolved.as_uri()
        if cache is not None:
            cache[cache_key] = result
        return result

    # Validate & optionally resize/compress via Pillow when available.
    try:
        from PIL import Image
    except ImportError:
        Image = None  # type: ignore[assignment]

    if Image is not None:
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.load()
                needs_resize = max_width > 0 and img.width > max_width
                wants_compress = max_width > 0 and (len(raw) > 120_000 or mime == "png")
                if needs_resize or wants_compress:
                    rgb = img.convert("RGB")
                    resized = None
                    try:
                        target_img = rgb
                        if needs_resize:
                            new_h = max(1, int(round(rgb.height * (max_width / rgb.width))))
                            resized = rgb.resize((max_width, new_h), Image.Resampling.LANCZOS)
                            target_img = resized
                        with io.BytesIO() as buf:
                            target_img.save(buf, format="JPEG", quality=82, optimize=True)
                            compressed = buf.getvalue()
                        if needs_resize or len(compressed) < len(raw):
                            raw = compressed
                            mime = "jpeg"
                    finally:
                        if resized is not None:
                            resized.close()
                        rgb.close()
        except Exception:
            # Reject undecodable/corrupted images rather than embedding raw bytes.
            if cache is not None:
                cache[cache_key] = ""
            return ""

    if budget_state is not None:
        if budget_state[0] + len(raw) > _MAX_TOTAL_EMBED_BYTES:
            if cache is not None:
                cache[cache_key] = ""
            return ""
        budget_state[0] += len(raw)

    result = f"data:image/{mime};base64,{base64.b64encode(raw).decode('ascii')}"
    if cache is not None:
        cache[cache_key] = result
    return result


def _render_warnings_banner(diff: RunDiffResult) -> str:
    warnings = list(getattr(diff, "warnings", []) or [])
    if not warnings:
        return ""
    items = "".join(f"<li>{escape(str(w))}</li>" for w in warnings)
    return (
        '<div class="warn-banner" role="alert">'
        '<div class="warn-banner-title" data-zh="门禁注意事项">Gate Warnings</div>'
        f"<ul>{items}</ul>"
        "</div>"
    )


def _render_ui_diff_section(diff: RunDiffResult) -> str:
    ui_diffs: list[dict[str, Any]] = list(getattr(diff, "ui_diffs", []) or [])
    if not ui_diffs:
        return ""
    cards: list[str] = []
    total_changes = 0
    for entry in ui_diffs:
        label = str(entry.get("label", "snapshot"))
        added = list(entry.get("added") or [])
        removed = list(entry.get("removed") or [])
        text_changed = list(entry.get("text_changed") or [])
        role_changed = list(entry.get("role_changed") or [])
        enabled_regressed = list(entry.get("enabled_regressed") or [])
        bounds_shifted = list(entry.get("bounds_shifted") or [])
        n_changes = (
            len(added)
            + len(removed)
            + len(text_changed)
            + len(role_changed)
            + len(enabled_regressed)
            + len(bounds_shifted)
        )
        total_changes += n_changes
        rows: list[str] = []
        for item in added:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            detail = f"{item.get('role', '')} {item.get('text', '')}".strip() if isinstance(item, dict) else "Added in candidate"
            rows.append(
                f'<tr><td><span class="diff-chip fixed" data-zh="+新增节点">+ADDED</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">{escape(detail)}</td></tr>'
            )
        for item in removed:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            detail = f"{item.get('role', '')} {item.get('text', '')}".strip() if isinstance(item, dict) else "Missing in candidate"
            rows.append(
                f'<tr><td><span class="diff-chip new" data-zh="-节点消失">-REMOVED</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">{escape(detail)}</td></tr>'
            )
        for item in enabled_regressed:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            rows.append(
                f'<tr><td><span class="diff-chip new" data-zh="禁用回归">DISABLED</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">enabled: True → False</td></tr>'
            )
        for item in text_changed:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            before = item.get("before", "") if isinstance(item, dict) else ""
            after = item.get("after", "") if isinstance(item, dict) else ""
            rows.append(
                f'<tr><td><span class="diff-chip persisting" data-zh="文本变化">TEXT</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">{escape(str(before))} → {escape(str(after))}</td></tr>'
            )
        for item in role_changed:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            before = item.get("before", "") if isinstance(item, dict) else ""
            after = item.get("after", "") if isinstance(item, dict) else ""
            rows.append(
                f'<tr><td><span class="diff-chip persisting" data-zh="角色变化">ROLE</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">{escape(str(before))} → {escape(str(after))}</td></tr>'
            )
        for item in bounds_shifted:
            elem_id = item.get("id", "") if isinstance(item, dict) else str(item)
            before = item.get("before", "") if isinstance(item, dict) else ""
            after = item.get("after", "") if isinstance(item, dict) else ""
            rows.append(
                f'<tr><td><span class="diff-chip persisting" data-zh="布局位移">SHIFTED</span></td>'
                f'<td class="mono">{escape(str(elem_id))}</td>'
                f'<td class="mono">{escape(str(before))} → {escape(str(after))}</td></tr>'
            )
        body = (
            '<div class="table-wrap"><table class="delta-table"><thead><tr>'
            '<th data-zh="类型">Change</th><th data-zh="节点 ID">Element</th><th data-zh="详情">Detail</th>'
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
            if rows
            else '<div class="ui-diff-clean" data-zh="语义 UI 树结构完全一致">Semantic UI tree unchanged.</div>'
        )
        badge_cls = "changed" if n_changes else "unchanged"
        cards.append(
            f'<details class="ui-diff-card"{"" if n_changes == 0 else " open"}>'
            "<summary>"
            f'<span class="vdiff-label mono">{escape(label)}</span>'
            f'<span class="vdiff-badge {badge_cls}" data-zh="{n_changes} 项结构变化">{n_changes} change(s)</span>'
            "</summary>"
            f'<div class="ui-diff-body">{body}</div>'
            "</details>"
        )
    return (
        '<section class="panel" id="ui-diff-section" aria-label="Semantic UI Tree Structural Diff">'
        '<div class="panel-head">'
        "<div>"
        '<h2 class="panel-title" data-zh="L3 语义 UI 树结构对比">L3 Semantic UI Tree Structural Diff</h2>'
        '<p class="panel-sub" data-zh="检测节点消失、禁用回归、文本/角色变更与布局位移（抗 3D 粒子/光照抖动）">'
        "Detects missing nodes, disabled regressions, text/role edits, and layout shifts (immune to 3D shader/particle noise)</p>"
        "</div>"
        f'<span class="tag mono" data-zh="{len(ui_diffs)} 组快照 · {total_changes} 项变化">{len(ui_diffs)} snapshot(s) · {total_changes} change(s)</span>'
        "</div>"
        f'<div class="ui-diff-list">{"".join(cards)}</div>'
        "</section>"
    )


def _render_visual_diff_section(
    diff: RunDiffResult,
    *,
    embed_max_width: int = 960,
    external_dir: Path | None = None,
) -> str:
    items: list[Any] = list(getattr(diff, "visual_diffs", []) or [])
    if not items:
        return ""

    status_zh = {
        "unchanged": "无变化",
        "changed": "有差异",
        "regressed": "视觉退化",
        "added": "新增快照",
        "removed": "移除快照",
        "size_mismatch": "尺寸不匹配",
    }
    max_limit = getattr(diff, "max_visual_diff_pct", None)
    min_ssim = getattr(diff, "min_ssim", None)
    limit_pill = (
        f'<span class="tag mono" data-zh="像素门禁 ≤ {max_limit:.2f}%">Limit ≤ {max_limit:.2f}%</span>'
        if max_limit is not None
        else ""
    )
    ssim_pill = (
        f'<span class="tag mono" data-zh="SSIM 门禁 ≥ {min_ssim:.3f}">SSIM ≥ {min_ssim:.3f}</span>'
        if min_ssim is not None
        else ""
    )
    regressed_n = sum(1 for it in items if getattr(it, "status", "") in {"regressed", "size_mismatch"})
    cards: list[str] = []
    image_cache: dict[tuple[str, int, str], str] = {}
    budget_state = [0]

    for idx, item in enumerate(items):
        status = str(getattr(item, "status", "changed"))
        label = str(getattr(item, "label", f"snapshot_{idx + 1}"))
        changed_pct = _safe_finite(getattr(item, "changed_pct", 0.0)) or 0.0
        rmse = _safe_finite(getattr(item, "rmse", 0.0)) or 0.0
        ssim = _safe_finite(getattr(item, "ssim", None))
        width = int(getattr(item, "width", 0) or 0)
        height = int(getattr(item, "height", 0) or 0)
        ignored_px = int(getattr(item, "ignored_pixels", 0) or 0)
        base_uri = _image_data_uri(
            str(getattr(item, "baseline_path", "")),
            max_width=embed_max_width,
            external_dir=external_dir,
            cache=image_cache,
            budget_state=budget_state,
        )
        cand_uri = _image_data_uri(
            str(getattr(item, "candidate_path", "")),
            max_width=embed_max_width,
            external_dir=external_dir,
            cache=image_cache,
            budget_state=budget_state,
        )
        heat_uri = _image_data_uri(
            str(getattr(item, "heatmap_path", "")),
            max_width=embed_max_width,
            external_dir=external_dir,
            cache=image_cache,
            budget_state=budget_state,
        )
        base_src = escape(base_uri, quote=True)
        cand_src = escape(cand_uri, quote=True)
        heat_src = escape(heat_uri, quote=True)
        ssim_html = (
            f'<span>SSIM: <strong>{ssim:.4f}</strong></span>'
            if ssim is not None
            else ""
        )

        can_split = bool(base_uri and cand_uri and status != "size_mismatch")
        default_view = (
            "split"
            if can_split
            else ("heatmap" if (heat_uri and not base_uri and not cand_uri) else "side-by-side")
        )
        dims = f"{width}×{height}" if width and height else "—"
        ignored_html = (
            f'<span class="tag mono" data-zh="忽略 {ignored_px} px">Ignored {ignored_px} px</span>'
            if ignored_px > 0
            else ""
        )

        tab_buttons: list[str] = []
        if can_split:
            tab_buttons.append(
                f'<button type="button" class="vdiff-tab{" active" if default_view == "split" else ""}" '
                'data-view="split" data-zh="左右卷帘">Split Slider</button>'
            )
        if heat_uri:
            tab_buttons.append(
                f'<button type="button" class="vdiff-tab{" active" if default_view == "heatmap" else ""}" '
                'data-view="heatmap" data-zh="差异热图">Diff Heatmap</button>'
            )
        tab_buttons.append(
            f'<button type="button" class="vdiff-tab{" active" if default_view == "side-by-side" else ""}" '
            'data-view="side-by-side" data-zh="并排对比">Side-by-Side</button>'
        )

        views_html: list[str] = []
        if can_split:
            views_html.append(
                f'<div class="vdiff-view" data-view="split"{"" if default_view == "split" else " hidden"}>'
                '<div class="split-wrap">'
                '<div class="split-stage" tabindex="0" role="group" aria-label="Before and after visual comparison">'
                f'<img class="vdiff-base-img" src="{base_src}" alt="Baseline {escape(label, quote=True)}">'
                f'<div class="split-after"><img class="vdiff-cand-img" src="{cand_src}" alt="Candidate {escape(label, quote=True)}"></div>'
                '<div class="split-divider"><div class="split-handle" aria-hidden="true">⇄</div></div>'
                '<span class="split-tag before" data-zh="基线 Before">Before</span>'
                '<span class="split-tag after" data-zh="候选 After">After</span>'
                "</div>"
                '<div class="split-slider-row mono">'
                '<span data-zh="基线">Before</span>'
                '<input type="range" class="split-range" min="0" max="100" value="50" aria-label="Split position">'
                '<span data-zh="候选">After</span>'
                '<span class="split-pct num">50%</span>'
                '<button type="button" class="btn split-reset" data-zh="居中复位">Center</button>'
                "</div>"
                "</div></div>"
            )
        if heat_uri:
            views_html.append(
                f'<div class="vdiff-view" data-view="heatmap"{"" if default_view == "heatmap" else " hidden"}>'
                f'<div class="heatmap-stage"><img src="{heat_src}" alt="Diff heatmap {escape(label, quote=True)}"></div>'
                "</div>"
            )

        if can_split and base_uri.startswith("data:"):
            base_pane = f'<img data-mirror-role="base" alt="Baseline {escape(label, quote=True)}">'
            cand_pane = f'<img data-mirror-role="cand" alt="Candidate {escape(label, quote=True)}">'
        else:
            base_pane = (
                f'<img src="{base_src}" alt="Baseline {escape(label, quote=True)}">'
                if base_uri
                else '<div class="sbs-missing" data-zh="基线无此快照">Snapshot not present in Baseline</div>'
            )
            cand_pane = (
                f'<img src="{cand_src}" alt="Candidate {escape(label, quote=True)}">'
                if cand_uri
                else '<div class="sbs-missing" data-zh="候选无此快照">Snapshot not present in Candidate</div>'
            )
        views_html.append(
            f'<div class="vdiff-view" data-view="side-by-side"{"" if default_view == "side-by-side" else " hidden"}>'
            '<div class="sbs-grid">'
            '<div class="sbs-pane"><div class="sbs-cap"><span data-zh="基线 (Baseline)">Baseline</span></div>'
            f"{base_pane}</div>"
            '<div class="sbs-pane"><div class="sbs-cap"><span data-zh="候选 (Candidate)">Candidate</span></div>'
            f"{cand_pane}</div>"
            "</div></div>"
        )

        cards.append(
            f'<article class="vdiff-card {escape(status)}" data-snapshot="{escape(label, quote=True)}">'
            '<div class="vdiff-head">'
            '<div class="vdiff-title-row">'
            f'<span class="vdiff-label mono">{escape(label)}</span>'
            f'<span class="vdiff-badge {escape(status)}" data-zh="{escape(status_zh.get(status, status), quote=True)}">{escape(status)}</span>'
            f"{ignored_html}"
            "</div>"
            '<div class="vdiff-metrics mono num">'
            f'<span><span data-zh="像素差异">Changed</span>: <strong>{changed_pct:.2f}%</strong></span>'
            f"<span>RMSE: <strong>{rmse:.2f}</strong></span>"
            f"{ssim_html}"
            f"<span>{escape(dims)}</span>"
            "</div>"
            "</div>"
            '<div class="vdiff-controls">'
            f'<div class="vdiff-tabs" role="tablist">{"".join(tab_buttons)}</div>'
            f'<span class="vdiff-split-hint mono" style="font-size:0.74rem;color:var(--ink-muted)" '
            f'data-zh="拖动滑块或按 ← / → 键精细对比"{"" if default_view == "split" else " hidden"}>'
            "Drag divider or use ← / → keys</span>"
            "</div>"
            f'<div class="vdiff-body">{"".join(views_html)}</div>'
            "</article>"
        )

    return (
        '<section class="panel" id="visual-diff-section" aria-label="Visual Snapshot Diff">'
        '<div class="panel-head">'
        "<div>"
        '<h2 class="panel-title" data-zh="视觉快照回归对比">Visual Snapshot Diff</h2>'
        '<p class="panel-sub" data-zh="像素级 Before / After 卷帘、差异热图与并排对比">'
        "Pixel-level Before / After split slider, diff heatmap, and side-by-side comparison</p>"
        "</div>"
        '<div style="display:flex;align-items:center;gap:0.45rem;flex-wrap:wrap">'
        f'<span class="tag mono" data-zh="{len(items)} 张快照 · {regressed_n} 项退化">{len(items)} snapshot(s) · {regressed_n} regressed</span>'
        f"{limit_pill}{ssim_pill}"
        "</div>"
        "</div>"
        f'<div class="vdiff-list">{"".join(cards)}</div>'
        "</section>"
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
        is_int = first.unit in _INTEGER_UNITS
        sub = f"{first.label}: {_fmt_num(first.delta, signed=True, unit=first.unit, as_int=is_int)}"
        lbl_zh = _METRIC_ZH_MAP.get(first.label, first.label)
        unit_zh = _UNIT_ZH_MAP.get(first.unit, first.unit)
        sub_zh = f"{lbl_zh}: {_fmt_num(first.delta, signed=True, unit=unit_zh, as_int=is_int)}"
        return val, val_zh, sub, sub_zh, "warn"
    if improved:
        first = improved[0]
        val = f"{len(improved)} improved"
        val_zh = f"{len(improved)} 项改善"
        is_int = first.unit in _INTEGER_UNITS
        sub = f"{first.label}: {_fmt_num(first.delta, signed=True, unit=first.unit, as_int=is_int)}"
        lbl_zh = _METRIC_ZH_MAP.get(first.label, first.label)
        unit_zh = _UNIT_ZH_MAP.get(first.unit, first.unit)
        sub_zh = f"{lbl_zh}: {_fmt_num(first.delta, signed=True, unit=unit_zh, as_int=is_int)}"
        return val, val_zh, sub, sub_zh, "ok"
    return "Stable", "平稳", f"{len(deltas)} metric(s) neutral", f"{len(deltas)} 项指标持平", "accent"


def render_diff_html(
    diff: RunDiffResult,
    *,
    title: str = "OpenPlaytest Regression Diff",
    embed_max_width: int = 960,
    external_assets: bool = False,
    output_dir: str | Path | None = None,
) -> str:
    """Render a self-contained Observatory Dark/Light HTML regression diff report."""
    from openplaytest.core.diff import render_diff_markdown

    if external_assets and output_dir is None:
        raise ValueError("external_assets=True requires a valid output_dir to resolve relative asset links.")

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
            '<h3 data-zh="两次运行均零缺陷">Zero Findings Across Both Runs</h3>'
            '<p data-zh="基线与候选两次运行均未记录任何缺陷。">'
            "Both Baseline and Candidate runs completed with zero recorded defects.</p>"
            "</div>"
        )
    else:
        empty_html = (
            '<div class="empty-state" id="empty-state" hidden>'
            f"{_SHIELD_OK_SVG}"
            '<h3 data-zh="无匹配缺陷">No Matching Findings</h3>'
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
        {''.join(f'<span style="overflow-wrap:anywhere">{escape(k)}: <strong class="mono">{escape(v)}</strong></span>' for k, v in diff.baseline_build.items())}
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
        {''.join(f'<span style="overflow-wrap:anywhere">{escape(k)}: <strong class="mono">{escape(v)}</strong></span>' for k, v in diff.candidate_build.items())}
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
  {_render_warnings_banner(diff)}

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

  {_render_visual_diff_section(diff, embed_max_width=embed_max_width, external_dir=Path(output_dir) if (external_assets and output_dir) else None)}
  {_render_ui_diff_section(diff)}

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
<script>{_DIFF_JS}</script>
</body>
</html>
"""


def generate_diff_html(
    diff: RunDiffResult,
    output_path: str | Path,
    *,
    title: str = "OpenPlaytest Regression Diff",
    embed_max_width: int = 960,
    external_assets: bool = False,
) -> Path:
    """Write the self-contained interactive HTML regression diff dashboard."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_diff_html(
            diff,
            title=title,
            embed_max_width=embed_max_width,
            external_assets=external_assets,
            output_dir=path.parent,
        ),
        encoding="utf-8",
    )
    return path
