"""Local, restartable patrol batches. The final patrol JSON is the commit record."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.ci_summary import incomplete_reason, load_patrol_result_json
from openplaytest.config import PlaytestConfig
from openplaytest.core.batch_store import SCHEMA, BatchStore
from openplaytest.core.build_info import collect_build
from openplaytest.core.exporter import EXPORT_FORMATS, export_run
from openplaytest.core.path_safety import is_reparse_or_symlink, resolve_within_root
from openplaytest.core.report import _atomic_text
from openplaytest.types import PatrolResult

TERMINAL = {"FAIL", "INCONCLUSIVE", "PASS"}
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z")


@contextmanager
def batch_lock(path: Path) -> Iterator[None]:
    """OS locks are released on process death. Never unlink a contended inode."""
    lock = path.with_suffix(".lock")
    if is_reparse_or_symlink(lock) or is_reparse_or_symlink(path):
        raise ValueError("Batch files must not be links")
    with lock.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Batch already in use") from exc
        yield


def _signature(cfg: PlaytestConfig) -> str:
    # Never persist raw options, command lines, environment or credentials.
    raw = asdict(cfg)
    raw.pop("report")
    raw["workdir"] = str(Path.cwd().resolve())
    raw["config_dir"] = str(getattr(cfg.runner, "_config_dir", ""))
    raw["adapter"].pop("token")
    for section in ("agent", "vlm_judge", "triage"):
        raw[section].pop("api_key")
    raw["runner"]["env"] = {
        k: v
        for k, v in cfg.runner.env.items()
        if not re.search("password|token|secret|api.?key|credential", k, re.I)
    }
    payload = json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def reached_limit(batch: dict) -> bool:
    return bool(
        (batch["limit"] and batch["completed"] >= batch["limit"])
        or (batch["seconds"] and batch["elapsed_sec"] >= batch["seconds"])
    )


def load_batch(path: Path) -> dict:
    return _validate_batch(BatchStore(path).read())


def _validate_batch(data: dict) -> dict:
    try:
        if data["schema"] != SCHEMA or not isinstance(data["attempts"], list):
            raise ValueError("Unsupported batch manifest")
        if not re.fullmatch(r"[0-9a-f]{32}", data["batch_id"]):
            raise ValueError("Invalid batch ID")
        if not re.fullmatch(r"[0-9a-f]{64}", data["config_sha256"]):
            raise ValueError("Invalid config digest")
        limit = data["limit"]
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("Invalid round limit")
        for key in ("elapsed_sec", "seconds"):
            n = data[key]
            if key == "seconds" and n is None:
                continue
            if (
                type(n) not in (float, int)
                or not math.isfinite(n)
                or n < 0
                or (key == "seconds" and not n)
            ):
                raise ValueError("Invalid batch duration")
        if not isinstance(data["project_name"], str) or type(data["completed"]) is not int:
            raise ValueError("Invalid batch progress")
        if (
            not isinstance(data["build_meta"], dict)
            or not isinstance(data["formats"], list)
            or any(fmt not in EXPORT_FORMATS for fmt in data["formats"])
        ):
            raise ValueError("Invalid batch metadata")
        seen = set()
        completed = 0
        last = None
        for row in data["attempts"]:
            rid = row["run_id"]
            if type(row["round"]) is not int or type(row["steps"]) is not int or row["steps"] < 0:
                raise ValueError("Invalid attempt progress")
            if not RUN_ID.fullmatch(rid) or rid in seen or row["round"] != completed + 1:
                raise ValueError("Invalid round sequence")
            if last not in (None, "PASS", "ABORTED") or (limit and completed >= limit):
                raise ValueError("Attempt after terminal result")
            seen.add(rid)
            last = row["status"]
            if last not in TERMINAL | {"ABORTED", "RUNNING"}:
                raise ValueError("Unknown attempt status")
            if last in TERMINAL:
                completed += 1
        if data["completed"] != completed or data["status"] not in TERMINAL | {
            "RUNNING",
            "ABORTED",
        }:
            raise ValueError("Inconsistent batch progress")
        if data["status"] in ("FAIL", "INCONCLUSIVE") and last != data["status"]:
            raise ValueError("Invalid terminal status")
        if data["status"] == "PASS" and (last != "PASS" or not reached_limit(data)):
            raise ValueError("Incomplete batch declared passing")
        if last in ("FAIL", "INCONCLUSIVE") and data["status"] != last:
            raise ValueError("Terminal failure cannot be resumed")
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("Malformed batch manifest") from exc
    return data


def evidence(path: Path, row: dict, build: dict) -> dict | None:
    """Validate immutable attempts, allowing a crash before the first checkpoint."""
    rid = row["run_id"]
    target = resolve_within_root(Path(rid) / "patrol_result.json", path.parent, allow_missing=True)
    complete = row["status"] in TERMINAL
    if not target.exists() and not complete and not row.get("steps"):
        return None
    data, _ = load_patrol_result_json(target)
    status = data.get("status")
    if data.get("run_id") != rid or status not in TERMINAL | {"ABORTED"}:
        raise ValueError(f"Wrong or missing patrol identity: {rid}")
    if type(data.get("ok")) is not bool or data["ok"] != (status == "PASS"):
        raise ValueError(f"Inconsistent outcome: {rid}")
    steps, findings = data.get("steps"), data.get("findings")
    if (
        not isinstance(steps, list)
        or not isinstance(findings, list)
        or (
            data.get("steps_total") != len(steps)
            or data.get("steps_passed") != sum(s["ok"] for s in steps)
            or data.get("findings_unique") != len(findings)
            or data.get("findings_total") != sum(f.get("count", 1) for f in findings)
            or any(
                not isinstance(f.get("fingerprint"), str) or not f["fingerprint"] for f in findings
            )
            or any(
                data.get(f"{sev.lower()}_count") != sum(f["severity"] == sev for f in findings)
                for sev in ("P0", "P1")
            )
        )
    ):
        raise ValueError(f"Inconsistent evidence: {rid}")
    if not isinstance(data.get("build_meta"), dict) or type(data.get("partial")) is not bool:
        raise ValueError(f"Malformed result metadata: {rid}")
    if data["partial"] and status != "INCONCLUSIVE":
        raise ValueError(f"Invalid partial outcome: {rid}")
    if status == "PASS" and (incomplete_reason(data) or not steps):
        raise ValueError(f"Incomplete passing patrol: {rid}")
    if status == "PASS":
        paths = data.get("report_paths")
        if not isinstance(paths, dict) or not paths.get("json"):
            raise ValueError(f"Missing report index: {rid}")
        for name, filename in (("html", "report.html"), ("markdown", "PATROL_REPORT.md")):
            if name in paths:
                artifact = resolve_within_root(filename, target.parent)
                if not artifact.is_file() or not artifact.stat().st_size:
                    raise ValueError(f"Missing report: {rid}/{filename}")
    if complete and (
        status != row["status"]
        or data.get("partial") is not False
        or row.get("steps") != len(steps)
        or row.get("p0") != data["p0_count"]
        or row.get("p1") != data["p1_count"]
    ):
        raise ValueError(f"Result disagrees with manifest: {rid}")
    if row["status"] == "ABORTED" and not data.get("partial") and status != "ABORTED":
        raise ValueError("Completed attempt marked interrupted")
    if status == "PASS" and any(
        data.get("build_meta", {}).get(k) != v for k, v in build.items() if k.startswith("sha256.")
    ):
        raise ValueError("Measured build differs from batch")
    return data


def _record(batch: dict, row: dict, data: dict | None, reason: str) -> None:
    if data:
        row.update(steps=data["steps_total"], p0=data["p0_count"], p1=data["p1_count"])
    if not data or data.get("partial") or data["status"] == "ABORTED":
        row.update(status="ABORTED", reason=reason)
        batch["status"] = "ABORTED"
        return
    row["status"] = data["status"]
    batch["completed"] += 1
    batch["status"] = data["status"] if data["status"] != "PASS" else "RUNNING"


def run_batch(
    cfg: PlaytestConfig,
    *,
    config_path: Path,
    resume: Path | None,
    quiet: bool,
    limit: int | None,
    seconds: float | None,
    formats: list[str],
    print_result: Callable[[PatrolResult], None],
) -> int:
    from openplaytest.core.batch_report import write_reports

    if seconds is not None and not math.isfinite(seconds):
        raise ValueError("Invalid batch duration")
    cfg.report.checkpoint_after_step = True
    batch_id = uuid.uuid4().hex
    path = (resume or Path(cfg.report.output_dir) / f"batch-{batch_id}.json").absolute()
    if resume and not path.is_file():
        raise ValueError(f"Missing batch manifest: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg.report.output_dir = str(path.parent)
    build: dict[str, str] = {}
    collect_build(cfg.runner, build)
    signature = _signature(cfg)
    with batch_lock(path):
        store = BatchStore(path)
        if resume:
            batch = _validate_batch(store.read())
            if batch["status"] in TERMINAL:
                raise ValueError("Batch already finalized. Start a new batch.")
            if signature != batch["config_sha256"] or build != batch["build_meta"]:
                raise ValueError("Config or build changed. Start a new batch.")
            if formats and formats != batch["formats"]:
                raise ValueError("Resume uses the original export formats")
            for row in batch["attempts"]:
                data = evidence(path, row, build)
                if row["status"] == "RUNNING":
                    _record(batch, row, data, "unclean shutdown")
        else:
            batch = dict(
                schema=SCHEMA,
                batch_id=batch_id,
                project_name=cfg.project_name,
                config_sha256=signature,
                build_meta=build,
                formats=formats,
                limit=limit,
                seconds=seconds,
                elapsed_sec=0.0,
                completed=0,
                status="RUNNING",
                attempts=[],
                started_ts=time.time(),
            )
        print(f"Batch             {path}", flush=True)
        attempts = batch["attempts"]
        start = time.monotonic()
        prior = batch["elapsed_sec"]

        def save() -> None:
            batch["elapsed_sec"] = prior + time.monotonic() - start
            store.checkpoint(batch)

        def finish() -> None:
            # Freeze active time before rendering so all views agree. A failed
            # overview must leave a passing batch resumable, but a terminal
            # failure must stay committed even if rendering fails.
            batch["elapsed_sec"] = prior + time.monotonic() - start
            if batch["status"] == "PASS":
                write_reports(path, final=batch)
                store.finish(batch)
            else:
                store.finish(batch)
                write_reports(path)

        def begin(rid: str) -> None:
            batch["status"] = "RUNNING"
            attempts.append(
                dict(
                    run_id=rid,
                    round=batch["completed"] + 1,
                    status="RUNNING",
                    steps=0,
                    started_ts=time.time(),
                )
            )
            save()

        def checkpoint(steps: int) -> None:
            attempts[-1]["steps"] = steps
            save()

        def export(row: dict) -> None:
            for fmt in batch["formats"]:
                directory = path.parent / row["run_id"]
                out = directory / (fmt.replace("-", "_") + ".md")
                text, _ = export_run(directory, fmt=fmt, config_hint=str(config_path))
                _atomic_text(out, text)

        save()
        try:
            if resume and attempts and attempts[-1]["status"] in TERMINAL:
                export(attempts[-1])
            while batch["status"] not in ("FAIL", "INCONCLUSIVE"):
                batch["elapsed_sec"] = prior + time.monotonic() - start
                if attempts and reached_limit(batch):
                    batch["status"] = "PASS" if attempts[-1]["status"] == "PASS" else "ABORTED"
                    break
                if attempts and (cfg.runner.client_cmd or cfg.runner.server_cmd):
                    cfg.blackbox.skip_existing_logs = True
                result = PatrolOrchestrator(
                    cfg,
                    quiet=quiet,
                    on_attempt=begin,
                    on_checkpoint=checkpoint,
                    expected_build=build,
                ).run()
                row = attempts[-1]
                _record(batch, row, evidence(path, row, build), "cancelled")
                save()
                export(row)
                print_result(result)
                if not result.ok:
                    break
        except (Exception, KeyboardInterrupt) as exc:
            if attempts and attempts[-1]["status"] == "RUNNING":
                row = attempts[-1]
                _record(batch, row, evidence(path, row, build), type(exc).__name__)
            if batch["status"] == "RUNNING":
                batch["status"] = "ABORTED"
            finish()
            raise
        finish()
        return 0 if batch["status"] == "PASS" else 1
