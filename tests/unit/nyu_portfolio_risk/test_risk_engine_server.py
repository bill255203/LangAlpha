"""The risk engine MCP server: its tools, their contract, and what needs no market data."""

from __future__ import annotations

import asyncio
import importlib
import json
import shutil

import pytest

from tests.unit.nyu_portfolio_risk.conftest import EXAMPLES, PLUGIN

TOOLS = {
    "list_portfolios",
    "get_risk",
    "get_stress",
    "run_scenario",
    "get_factor_exposure",
    "get_performance",
    "get_fund_risk",
}


@pytest.fixture(scope="module")
def server():
    return importlib.import_module(
        "src.packs.nyu_risk.plugins.nyu_portfolio_risk.risk_engine_mcp_server"
    )


def test_the_bundle_declares_it():
    servers = json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]
    args = servers["nyu_risk_engine"]["args"]
    assert args[:2] == ["run", "python"] and (PLUGIN.parents[4] / args[2]).is_file()
    ext = json.loads((PLUGIN / "plugin.json").read_text())["extensions"]["ai.langalpha"]
    assert "nyu_risk_engine" in ext["servers"]
    # The skills keep working without it.
    assert all(s["needs_servers"] == [] for s in ext["skills"].values())


def test_every_tool_reads_only_and_documents_its_reply(server):
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        assert getattr(t.annotations, "read_only_hint", None) or getattr(
            t.annotations, "readOnlyHint", None
        ), t.name
        returns = t.description.split("Returns:")[1].strip()
        assert returns.startswith("dict:") and "On error" in returns, t.name


def test_list_portfolios_reads_the_profile(server, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reply = server.list_portfolios()
    assert reply["error"] == "not_found" and "import" in reply["detail"]
    profile = tmp_path / ".agents/user/profile"
    profile.mkdir(parents=True)
    shutil.copy(EXAMPLES, profile / "positions.json")
    reply = server.list_portfolios()
    assert [r["name"] for r in reply["data"]] == ["pm_equity", "pm_macro"]
    assert reply["data"][0]["positions"] == 28 and reply["data"][0]["access"] == "write"
    assert reply["source"] == server.SOURCE


def test_run_scenario_takes_exactly_one_kind(server):
    assert server.run_scenario("total")["error"] == "invalid_argument"
    assert (
        server.run_scenario("total", equity_shock_pct=-10, rates_shock_bp=50)["error"]
        == "invalid_argument"
    )
    assert (
        server.run_scenario("total", start="2023-03-08")["error"] == "invalid_argument"
    )
