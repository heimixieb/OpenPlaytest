"""Tests for patrol exports through the renderers, CLI, and MCP."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from openplaytest.adapters.l0_blackbox import L0BlackboxAdapter
from openplaytest.brains.mcp_server import PlaytestMCPServer
from openplaytest.cli import main
from openplaytest.config import BlackboxConfig
from openplaytest.core.blackbox import DualSideBlackbox
from openplaytest.core.exporter import export_run, render_agent_brief, render_github_issue


@pytest.fixture
def patrol() -> dict[str, Any]:
    return {
        "run_id": "run-123",
        "adapter_level": "L2",
        "brain_name": "scripted",
        "report_paths": {"html": "report.html"},
        "findings": [
            {
                "fingerprint": "fp-info",
                "severity": "INFO",
                "category": "client_error",
                "title": "Informational finding",
            },
            {
                "fingerprint": "fp-crash",
                "severity": "P0",
                "category": "crash_or_hang",
                "title": "Journal crashes",
                "source": "client",
                "count": 3,
                "sample_message": "NullReferenceException",
                "client_context": ["at Journal.Open()"],
                "server_context": ["inventory RPC started"],
                "screenshot_path": "clips/journal/keyframe.png",
                "replay_path": "clips/journal",
                "repro_actions": [
                    {
                        "ts": 100.0,
                        "type": "invoke",
                        "payload": {"action": "open_buggy_panel"},
                    },
                    {
                        "ts": 100.2,
                        "type": "click_element",
                        "payload": {"target": "btn_buggy_journal"},
                    },
                ],
            },
            {
                "fingerprint": "fp-warning",
                "severity": "P2",
                "category": "client_error",
                "title": "Journal flickers",
            },
            {
                "fingerprint": "fp-server",
                "severity": "P1",
                "category": "server_error",
                "title": "Inventory RPC fails",
            },
        ],
    }


@pytest.fixture
def saved_run(tmp_path: Path, patrol: dict[str, Any]) -> Path:
    result_file = tmp_path / patrol["run_id"] / "patrol_result.json"
    result_file.parent.mkdir()
    result_file.write_text(json.dumps(patrol), encoding="utf-8")
    return result_file


@pytest.mark.parametrize("render", [render_agent_brief, render_github_issue])
def test_render_findings(render, patrol: dict[str, Any], tmp_path: Path) -> None:
    markdown = render(patrol, tmp_path, config_hint="config with spaces.toml")
    finding_titles = [
        "[P0] Journal crashes",
        "[P1] Inventory RPC fails",
        "[P2] Journal flickers",
        "[INFO] Informational finding",
    ]
    indices = [markdown.index(title) for title in finding_titles]
    assert indices == sorted(indices)
    assert "NullReferenceException" in markdown
    assert "1. [0.00s] invoke: open_buggy_panel" in markdown
    assert "2. [0.20s] click_element: target=btn_buggy_journal" in markdown
    assert "at Journal.Open()" in markdown
    assert "inventory RPC started" in markdown
    assert "clips/journal/keyframe.png" in markdown
    assert "openplaytest repro-verify" in markdown
    assert (
        "--config 'config with spaces.toml' --finding fp-crash" in markdown
        or '--config "config with spaces.toml" --finding fp-crash' in markdown
    )

    filtered = render(patrol, tmp_path, finding_fingerprint="fp-crash")
    assert finding_titles[0] in filtered
    assert all(title not in filtered for title in finding_titles[1:])
    if render is render_agent_brief:
        assert "Source:** client" in filtered
        assert "openplaytest replay" in filtered
    else:
        assert filtered.startswith("# [P0] Journal crashes (fp-crash)")
        assert "| Adapter | L2 |" in filtered
        assert "| Brain | scripted |" in filtered
        assert "| Occurrences | 3 |" in filtered
        assert "<details><summary>Client Logs / Stack Trace</summary>" in filtered
        assert "<details><summary>Correlated Server Logs (±5s)</summary>" in filtered
        assert "report.html" in filtered

    with pytest.raises(ValueError, match="missing-fp"):
        render(patrol, tmp_path, finding_fingerprint="missing-fp")
    assert "No findings" in render({"run_id": "empty", "findings": []}, tmp_path)


@pytest.mark.parametrize("render", [render_agent_brief, render_github_issue])
@pytest.mark.parametrize("direct_path", [False, True])
def test_render_loads_repro_jsonl(
    render, patrol: dict[str, Any], tmp_path: Path, direct_path: bool
) -> None:
    finding = patrol["findings"][1]
    finding["repro_actions"] = []
    directory = tmp_path / finding["replay_path"]
    directory.mkdir(parents=True)
    trace = directory / "repro.jsonl"
    trace.write_text(
        '\n{"ts": 9.5, "type": "click_element", "payload": {"target": "journal"}}\n'
        '\n{"ts": 9.0, "type": "invoke", "payload": {"action": "open_panel"}}\n',
        encoding="utf-8",
    )
    if direct_path:
        finding["replay_path"] = str(trace)

    markdown = render(patrol, tmp_path, finding_fingerprint="fp-crash")
    assert "1. [0.00s] invoke: open_panel" in markdown
    assert "2. [0.50s] click_element: target=journal" in markdown


def test_export_run_rejects_unknown_format(saved_run: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported export format"):
        export_run(saved_run, fmt="text")


def test_cli_exports_to_file_and_stdout(
    saved_run: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs_dir = saved_run.parent.parent
    out = runs_dir / "exports" / "brief.md"
    args = ["export", str(saved_run.parent), "--format", "agent-brief", "--out", str(out)]
    assert main(args) == 0
    assert capsys.readouterr().out == f"Exported          {out}\n"
    assert "OpenPlaytest Agent Brief — run-123" in out.read_text(encoding="utf-8")

    args = ["export", str(runs_dir), "--format", "github-issue", "--finding", "fp-crash"]
    assert main(args) == 0
    markdown = capsys.readouterr().out
    assert markdown.startswith("# [P0] Journal crashes (fp-crash)")
    assert "fp-info" not in markdown


def test_mcp_exports_saved_and_live_findings(saved_run: Path, tmp_path: Path) -> None:
    server_log = tmp_path / "server.log"
    server_log.write_text("[ERROR] inventory sync failed\n", encoding="utf-8")
    blackbox = DualSideBlackbox(BlackboxConfig(), server_log_path=server_log)
    adapter = L0BlackboxAdapter()
    server = PlaytestMCPServer(adapter, blackbox=blackbox)

    def request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        )
        assert response is not None
        assert "error" not in response
        return response["result"]

    def export(arguments: dict[str, Any]) -> dict[str, Any]:
        result = request(
            "tools/call", {"name": "playtest_export_agent_brief", "arguments": arguments}
        )
        assert not result.get("isError")
        (content,) = result["content"]
        return json.loads(content["text"])

    assert "playtest_export_agent_brief" in {
        tool["name"] for tool in request("tools/list")["tools"]
    }
    saved = export({"run_dir": str(saved_run), "finding": "fp-crash"})
    assert saved["format"] == "agent-brief"
    assert "Journal crashes" in saved["markdown"]
    assert "fp-info" not in saved["markdown"]

    with patch.object(adapter, "drain_errors", wraps=adapter.drain_errors) as drain_errors:
        live = export({"format": "github-issue"})
    drain_errors.assert_called_once_with()
    assert live["format"] == "github-issue"
    assert "inventory sync failed" in live["markdown"]
    assert "| Run ID | live |" in live["markdown"]
