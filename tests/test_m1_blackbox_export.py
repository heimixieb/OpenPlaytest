import json
import re
import shlex
from datetime import datetime, timezone

import pytest

from openplaytest.ci_summary import render_pr_summary
from openplaytest.config import BlackboxConfig, PlaytestConfig
from openplaytest.core import exporter
from openplaytest.core.blackbox import DualSideBlackbox, normalize_fingerprint
from openplaytest.types import FindingCategory, Severity


@pytest.fixture
def burst(tmp_path):
    client_log = tmp_path / "client.log"
    server_log = tmp_path / "server.log"
    client_lines = [f"Client startup line {index}: {'x' * 550}" for index in range(2500)]
    error_lines = {}
    for index in range(59):
        key = "schedules" if index == 0 else f"schedules_{index}"
        position = 30 + 40 * index
        error_lines[key] = position
        client_lines[position] = f"KeyError: '{key}' | {'y' * 650}"
    server_lines = [f"Server startup line {index}: {'z' * 550}" for index in range(2500)]
    server_lines[300] = "[ERROR] rpc ignored method_id=659795494"
    client_log.write_text("\n".join(client_lines) + "\n", encoding="utf-8")
    server_log.write_text("\n".join(server_lines) + "\n", encoding="utf-8")

    blackbox = DualSideBlackbox(BlackboxConfig(), client_log, server_log)
    assert len(blackbox.poll_logs()) == 60
    assert blackbox.poll_logs() == []
    findings = blackbox.findings()
    assert len(findings) == 60
    for finding in findings:
        assert len(finding.title) <= 120
        assert len(finding.sample_message) <= 500
        for context in (finding.client_context, finding.server_context):
            assert len(context) == 50
            assert all(len(line) <= 400 for line in context)
        if finding.source == "client":
            key = finding.sample_message.split("'")[1]
            position = error_lines[key]
            assert finding.title.startswith(f"Client error: KeyError: '{key}'")
            assert finding.client_context[24].startswith(f"Client startup line {position - 1}:")
            assert finding.client_context[25].startswith(f"KeyError: '{key}' |")
            assert finding.client_context[26].startswith(f"Client startup line {position + 1}:")
            assert finding.client_context[25].endswith("... [truncated]")
            assert finding.sample_message.endswith("... [truncated]")
        else:
            assert finding.title == "Server error: rpc ignored method_id=659795494"
            assert finding.server_context[25] == server_lines[300]

    actions = [
        {"type": "move_keys_tick", "ts": index / 10, "payload": {"key": "w"}}
        for index in range(150)
    ]
    actions += [
        {"type": "invoke", "ts": 15.0, "payload": {"action": "open_menu"}},
        {"type": "move_keys_tick", "ts": 16.0},
        {"type": "move_keys_tick", "ts": 17.0},
    ]
    return {
        "run_id": "startup-burst",
        "findings": [
            {
                "fingerprint": finding.fingerprint,
                "severity": finding.severity.value,
                "category": finding.category.value,
                "title": finding.title,
                "source": finding.source,
                "count": finding.count,
                "sample_message": finding.sample_message,
                "client_context": finding.client_context,
                "server_context": finding.server_context,
                "repro_actions": actions,
            }
            for finding in findings
        ],
    }


def test_default_export_budgets_for_startup_burst(burst, tmp_path):
    for render, budget in ((exporter.export_github_issue, 60000), (exporter.export_agent_brief, 80000)):
        markdown = render(burst, tmp_path)
        assert len(markdown) <= budget
        assert len(markdown.encode("utf-8")) < (64 if budget == 60000 else 80) * 1024
        assert "Export truncated" in markdown
        assert "Client error: KeyError: 'schedules'" in markdown
        assert "20 context line(s) omitted" in markdown
        assert "1. [0.00s] move_keys_tick (150 ticks)" in markdown
        assert "2. [15.00s] invoke: open_menu" in markdown
        assert "3. [16.00s] move_keys_tick (2 ticks)" in markdown
        assert markdown.count("```") % 2 == 0
        assert markdown.count("<details>") == markdown.count("</details>")


@pytest.mark.parametrize(
    ("render", "char_budget", "byte_budget"),
    [(exporter.export_github_issue, 60_000, 65_536), (exporter.export_agent_brief, 80_000, 81_920)],
)
def test_multibyte_export_respects_budgets_and_closes_fences(
    burst, tmp_path, render, char_budget, byte_budget,
):
    line = "汉字😀" * 125 + " " + chr(96) * 3
    findings = [
        {**finding, "sample_message": line, "client_context": [line] * 30,
         "server_context": [line] * 30}
        for finding in burst["findings"][:18]
    ]
    data = {**burst, "findings": findings}
    markdown = render(data, tmp_path, max_findings=len(findings))
    assert "汉字😀" in markdown
    assert "Export truncated" in markdown

    fence = None
    closed = 0
    for output_line in markdown.splitlines():
        marker = re.fullmatch(r"(\x60{3,})(\w*)", output_line)
        if marker is None:
            continue
        if fence is None:
            fence = marker[1]
        else:
            assert marker[1] == fence and marker[2] == ""
            fence = None
            closed += 1
    assert fence is None
    assert closed > 0
    assert markdown.count("<details>") == markdown.count("</details>")
    assert len(markdown) <= char_budget
    assert len(markdown.encode("utf-8", errors="strict")) <= byte_budget


def test_export_run_overrides(burst, tmp_path):
    result = tmp_path / "patrol_result.json"
    result.write_text(json.dumps(burst), encoding="utf-8")
    out = tmp_path / "reports" / "brief.md"
    markdown, path = exporter.export_run(
        result, out_path=out, max_findings=1, max_context_lines=2, max_chars=6000
    )
    assert path == out
    assert out.read_text(encoding="utf-8") == markdown
    assert markdown.count("48 context line(s) omitted") == 2
    assert "59 finding(s) omitted" in markdown


def test_export_run_selects_only_the_requested_fingerprint(tmp_path):
    common = {"severity": "P1", "category": "client_error"}
    other = {**common, "fingerprint": "alpha", "title": "Inventory stall",
             "sample_message": "The inventory grid froze"}
    target = {**common, "fingerprint": "beta", "title": "Audio dropout",
              "sample_message": "The sound mixer went silent"}
    result = tmp_path / "patrol_result.json"
    result.write_text(
        json.dumps({"run_id": "fingerprint-selection", "findings": [other, target]}),
        encoding="utf-8",
    )
    issue, _ = exporter.export_run(
        result, fmt="github-issue", finding_fingerprint=target["fingerprint"]
    )
    assert target["title"] in issue
    assert target["sample_message"] in issue
    assert other["title"] not in issue
    assert other["sample_message"] not in issue


def test_pr_summary_details(burst):
    summary = render_pr_summary(burst, max_findings=1)
    finding = burst["findings"][0]
    assert "| Message | Fingerprint |" in summary
    row = next(line for line in summary.splitlines() if line.startswith("| P1 |"))
    message, fingerprint, _ = row.rsplit(" |", 2)
    message = message.rsplit(" | ", 1)[1].replace(r"\|", "|")
    assert r"\|" in row
    import html as _html

    assert _html.unescape(message) == finding["sample_message"][:97] + "..."
    assert len(_html.unescape(message)) == 100
    assert fingerprint.strip() == finding["fingerprint"][:10]
    stress = render_pr_summary({"slots": [], "aggregated_findings": [finding]}, max_findings=1)
    assert "| Clients | Message | Fingerprint |" in stress


def test_poll_inline_timestamps_and_correlation(tmp_path, monkeypatch):
    now = datetime(2026, 12, 8, 12, 0, 0)
    monkeypatch.setattr("openplaytest.core.blackbox.time.time", lambda: now.timestamp())
    client = tmp_path / "client.log"
    server = tmp_path / "server.log"
    client.write_text("2026-12-08 12:00:00 Error: client failure\n", encoding="utf-8")
    utc = datetime.fromtimestamp(now.timestamp(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    server.write_text(
        f"11:59:40.000 unrelated\n11:59:59.750 relevant\n{utc} ERROR: server failure\n",
        encoding="utf-8",
    )
    blackbox = DualSideBlackbox(BlackboxConfig(), client, server)
    client_event, server_event = blackbox.poll_logs()
    assert client_event.ts == server_event.ts == now.timestamp()
    client_finding = next(finding for finding in blackbox.findings() if finding.source == "client")
    assert client_finding.title == "Client error: client failure"
    assert client_finding.server_context == ["11:59:59.750 relevant", f"{utc} ERROR: server failure"]


def test_config_limits_and_fingerprint_stability():
    config = PlaytestConfig.from_dict({"blackbox": {
        "max_context_lines": 1, "max_line_chars": 25, "max_sample_message_chars": 30,
    }}).blackbox
    full_message = "ERROR: failure " + "x" * 80
    finding = DualSideBlackbox(config).record_finding(
        Severity.P1, FindingCategory.CLIENT_ERROR, "Failure", "client", full_message,
        client_context=["a" * 50, "b" * 50], server_context=["c" * 50, "d" * 50],
    )
    assert finding.fingerprint == normalize_fingerprint("client", FindingCategory.CLIENT_ERROR, full_message)
    assert finding.client_context == ["a" * 10 + "... [truncated]"]
    assert finding.server_context == ["c" * 10 + "... [truncated]"]
    assert finding.sample_message == full_message[:15] + "... [truncated]"


def test_repro_verify_shell_quoting(monkeypatch, tmp_path):
    windows_run = r"D:\playtest runs\build $1"
    windows_config = r"D:\playtest config\agent's.toml"
    with monkeypatch.context() as patch:
        patch.setattr(exporter.os, "name", "nt")
        command = exporter._verification({}, windows_run, windows_config, "abc")
    assert '"D:\\playtest runs\\build `$1"' in command
    assert f'--config "{windows_config}"' in command
    with monkeypatch.context() as patch:
        patch.setattr(exporter.os, "name", "posix")
        run = str(tmp_path / "run with 'quotes'")
        command = exporter._verification({}, run, "my config.toml", "abc")
    assert shlex.split(command.splitlines()[1]) == [
        "openplaytest", "repro-verify", run, "--config", "my config.toml", "--finding", "abc",
    ]
