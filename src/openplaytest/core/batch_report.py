"""Offline batch overview and CI verdict, derived from committed patrol evidence."""

from __future__ import annotations

from html import escape
from pathlib import Path
from urllib.parse import quote

from openplaytest.ci_summary import SUMMARY_MARKER, evaluate_gate
from openplaytest.core.batch import evidence, load_batch
from openplaytest.core.exporter import _markdown_cell
from openplaytest.core.path_safety import resolve_within_root
from openplaytest.core.report import _atomic_json, _atomic_text


def _links(directory: Path, finding: dict) -> dict:
    links = {}
    for key, raw in (
        ("Frame", finding.get("screenshot_path")),
        ("Video", (finding.get("meta") or {}).get("video")),
        ("Replay", finding.get("replay_path")),
    ):
        if not isinstance(raw, str) or not raw:
            continue
        try:
            file = resolve_within_root(raw, directory)
            if file.is_dir():
                file = resolve_within_root(file / "repro.jsonl", directory)
            if file.is_file() and file.suffix.lower() in (
                ".png",
                ".jpg",
                ".jpeg",
                ".mp4",
                ".jsonl",
            ):
                links[key] = quote(file.relative_to(directory.parent.resolve()).as_posix())
        except (OSError, ValueError):
            continue
    return links


def summarize_batch(path: Path, fail_on: str = "P0", *, final: dict | None = None) -> dict:
    batch = final if final is not None else load_batch(path)
    if fail_on.upper() not in ("P0", "P1", "P2", "NONE"):
        raise ValueError("Invalid fail-on threshold")
    reasons = [] if batch["status"] == "PASS" else [batch["status"]]
    active: dict[str, dict] = {}
    history: dict[str, dict] = {}
    attempts = []
    counts = dict.fromkeys(("P0", "P1", "P2"), 0)
    interrupted = 0
    for row in batch["attempts"]:
        data = evidence(path, row, batch["build_meta"])
        rid = row["run_id"]
        directory = path.parent / rid
        archived = row["status"] in ("ABORTED", "RUNNING")
        interrupted += row["status"] == "ABORTED"
        link = None
        if data:
            filename = (
                "report.html" if (directory / "report.html").is_file() else "patrol_result.json"
            )
            resolve_within_root(filename, directory)
            link = rid + "/" + filename
        attempts.append({**row, "report": link})
        if not data:
            continue
        if not archived:
            passed, reason = evaluate_gate(data, fail_on)
            if not passed:
                reasons.append(f"#{row['round']} {reason}")
        groups = history if archived else active
        for finding in data["findings"]:
            fp = finding["fingerprint"]
            severity = finding["severity"]
            count = finding.get("count", 1)
            if not archived and severity in counts:
                counts[severity] += count
            item = groups.setdefault(
                fp,
                dict(
                    fingerprint=fp,
                    title=str(finding.get("title") or fp),
                    severity=severity,
                    first=row["round"],
                    total=0,
                    occurrences=[],
                ),
            )
            item["last"] = row["round"]
            item["total"] += count
            if severity < item["severity"]:
                item["severity"] = severity
            item["occurrences"].append(
                dict(
                    round=row["round"],
                    count=count,
                    report=link,
                    links=_links(directory, finding),
                )
            )
    return dict(
        batch_id=batch["batch_id"],
        project_name=batch["project_name"],
        status=batch["status"],
        limit=batch["limit"],
        seconds=batch["seconds"],
        elapsed_sec=batch["elapsed_sec"],
        completed=batch["completed"],
        interrupted=interrupted,
        recovered=sum(
            r["status"] == "ABORTED" and r["round"] <= batch["completed"] for r in attempts
        ),
        build_meta=batch["build_meta"],
        fail_on=fail_on.upper(),
        passed=not reasons,
        reasons=reasons,
        counts=counts,
        attempts=attempts,
        findings=sorted(active.values(), key=lambda f: (f["severity"], -f["total"])),
        historical_findings=list(history.values()),
    )


def markdown(report: dict, title: str = "OpenPlaytest") -> str:
    cell = _markdown_cell
    gate = "PASS" if report["passed"] else "BLOCKED"
    lines = [
        SUMMARY_MARKER,
        f"# {cell(title)} · Batch / 批次",
        "",
        f"**{gate}** · {report['fail_on']} · {cell(report['project_name'])}",
        f"- Rounds / 已完成 {report['completed']} / {report['limit'] or '—'}",
        f"- Runtime / 运行时间 {report['elapsed_sec']:.1f} s",
        f"- Interruptions / 中断 {report['interrupted']} · Recovered / 已恢复 {report['recovered']}",
        "- " + " · ".join(f"{k} × {v}" for k, v in report["counts"].items()),
        *[f"- {cell(reason)}" for reason in report["reasons"][:10]],
    ]
    for key, label in (
        ("findings", "Findings / 缺陷"),
        ("historical_findings", "Interrupted attempts / 中断证据"),
    ):
        lines.extend(["", f"## {label} ({len(report[key])})", ""])
        for item in report[key][:50]:
            lines.append(
                f"- {item['severity']} · {cell(item['title'], 180)} × {item['total']} "
                f"· #{item['first']} – #{item['last']} · {cell(item['fingerprint'], 80)}"
            )
    lines.extend(["", "## Attempts / 巡检记录", ""])
    for row in report["attempts"][-100:]:
        lines.append(
            f"- #{row['round']} · {row['status']} · {row['run_id']} · {cell(row.get('reason', ''))}"
        )
    lines.append("\nFull evidence / 完整证据 → " + f"batch-{report['batch_id']}.html")
    return "\n".join(lines)


def _label(en: str, zh: str) -> str:
    return f'<span lang="en">{en}</span><span lang="zh">{zh}</span>'


def render_html(r: dict) -> str:
    template = (Path(__file__).parent / "report_assets" / "batch.html").read_text(encoding="utf-8")
    verdict = _label("Passed", "通过") if r["passed"] else _label("Blocked", "未通过")
    tone = "good" if r["passed"] else "bad"
    elapsed = int(r["elapsed_sec"])
    metrics = [
        ("Rounds", "完成轮次", f"{r['completed']} / {r['limit'] or '—'}"),
        (
            "Active time",
            "运行时间",
            f"{elapsed // 3600:02}:{elapsed // 60 % 60:02}:{elapsed % 60:02}",
        ),
        ("Interruptions", "历史中断", r["interrupted"]),
        ("Recovered", "已恢复", r["recovered"]),
        ("Unique findings", "独立缺陷", len(r["findings"])),
    ]
    body = [
        f'<header><div><div class="eyebrow">OPENPLAYTEST　/　{_label("PATROL BATCH", "巡检批次")}</div>'
        f"<h1>{escape(r['project_name'])}</h1><code>{r['batch_id']}</code></div>"
        f'<strong class="{tone}">{verdict} · {r["fail_on"]}</strong></header>',
        '<div class="metrics">'
        + "".join(f"<article>{_label(en, zh)}<b>{value}</b></article>" for en, zh, value in metrics)
        + "</div>",
        "<p>"
        + "　".join(f'<b class="{key}">{key} × {count}</b>' for key, count in r["counts"].items())
        + "</p>",
        *[f'<p class="bad">{escape(reason)}</p>' for reason in r["reasons"]],
    ]
    for key, label in (
        ("findings", _label("Findings", "本批缺陷")),
        ("historical_findings", _label("Interrupted attempts", "中断记录中的缺陷")),
    ):
        body.append(f"<h2>{label} · {len(r[key])}</h2>")
        for item in r[key]:
            body.append(
                f'<details><summary><b class="{item["severity"]}">{item["severity"]}</b>　'
                f"{escape(item['title'])}　× {item['total']}　"
                f"<small>#{item['first']} → #{item['last']}</small></summary>"
                f"<code>{escape(item['fingerprint'])}</code>"
            )
            for hit in item["occurrences"]:
                links = "".join(
                    f'<a href="{url}">{_label(k, {"Video": "录像", "Frame": "截图", "Replay": "复现轨迹"}[k])}</a>'
                    for k, url in hit["links"].items()
                )
                body.append(
                    f'<div class="row">#{hit["round"]} × {hit["count"]}'
                    f'<a href="{hit["report"]}">{_label("Evidence & steps", "证据与复现步骤")}</a>{links}</div>'
                )
            body.append("</details>")
    body.append(f"<h2>{_label('Attempt history', '逐轮记录')}</h2>")
    for row in r["attempts"]:
        rid = row["run_id"]
        link = f'<a href="{row["report"]}">{rid}</a>' if row["report"] else rid
        body.append(
            f'<div class="row"><b>#{row["round"]}</b> {row["status"]} {link}'
            f" <small>P0 × {row.get('p0', 0)}　P1 × {row.get('p1', 0)}"
            f"　{escape(str(row.get('reason', '')))}</small></div>"
        )
    return template.replace("<!--BODY-->", "\n".join(body))


def write_reports(path: Path, *, final: dict | None = None) -> None:
    report = summarize_batch(path, final=final)
    _atomic_text(path.with_suffix(".html"), render_html(report))
    _atomic_text(path.with_suffix(".md"), markdown(report) + "\n")
    _atomic_json(path.with_suffix(".summary.json"), report)
