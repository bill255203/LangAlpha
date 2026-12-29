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
    "get_ledger",
    "check_limits",
    "optimize_book",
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


BOOK_TOOLS = (
    "get_risk",
    "get_stress",
    "run_scenario",
    "get_factor_exposure",
    "get_performance",
    "get_ledger",
    "check_limits",
    "optimize_book",
)


def test_a_book_must_be_named(server, tmp_path, monkeypatch):
    """No tool falls back to "total": every book's figures would pass for one's."""
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in BOOK_TOOLS:
        t = tools[name]
        schema = getattr(t, "input_schema", None) or t.inputSchema
        assert "portfolio" in schema["required"], name
    with pytest.raises(TypeError, match="portfolio"):
        server.get_risk()

    # A blank name is refused too, before anything is priced.
    monkeypatch.setattr(server, "_book", lambda: {"books": {}, "results": {}})
    monkeypatch.setattr(server, "_trades", lambda: [object()])
    profile = tmp_path / ".agents/user/profile"
    profile.mkdir(parents=True)
    (profile / "pnl.json").write_text('{"books": []}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name in ("get_risk", "get_stress", "get_factor_exposure", "get_ledger"):
        reply = getattr(server, name)(" ")
        assert reply["error"] == "invalid_argument" and "total" in reply["detail"], name
    reply = server.run_scenario("", equity_shock_pct=-10)
    assert reply["error"] == "invalid_argument" and "name the book" in reply["detail"]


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


def _market(rf):
    import numpy as np
    import pandas as pd

    idx = pd.bdate_range(end="2026-12-24", periods=600)
    rng = np.random.default_rng(3)
    cols = {s: 100 * np.cumprod(1 + rng.normal(0, 0.015, len(idx))) for s in ("AAA", "BBB", "CCC", "SPY")}
    cols["^TNX"] = 4 + np.cumsum(rng.normal(0, 0.02, len(idx)))
    closes = pd.DataFrame(cols, index=idx)
    return rf.MarketData(as_of=idx[-1].date(), closes=closes, risk_free=0.04)


@pytest.fixture
def engine(server, tmp_path, monkeypatch):
    """The engine over a saved book and synthetic prices, no network."""
    monkeypatch.chdir(tmp_path)
    refresh, _ = server._modules()
    md = _market(refresh)
    calls = []

    def fake(positions, today=None):
        calls.append(sorted({p.price_symbol for p in positions if p.price_symbol}))
        return md

    monkeypatch.setattr(refresh, "fetch_market_data", fake)
    monkeypatch.setattr(refresh, "SCENARIOS", [s for s in refresh.SCENARIOS if s["kind"] != "historical"])
    server._cache.clear()
    profile = tmp_path / ".agents/user/profile"
    profile.mkdir(parents=True)
    last = md.closes.iloc[-1]
    (profile / "positions.json").write_text(json.dumps({"portfolios": [{"name": "eq", "fund": "f", "positions": [
        {"symbol": "AAA", "instrument_type": "equity", "quantity": 500, "theme": "tech"},
        {"symbol": "BBB", "instrument_type": "equity", "quantity": 300, "theme": "energy"},
    ]}]}))
    (profile / "trades.json").write_text(json.dumps({"trades": [
        {"portfolio": "eq", "date": "2026-03-02", "symbol": "AAA", "instrument_type": "equity", "quantity": 500, "price": 90},
        {"portfolio": "eq", "date": "2026-03-02", "symbol": "BBB", "instrument_type": "equity", "quantity": 400, "price": 80, "fill_id": "b1"},
        {"portfolio": "eq", "date": "2026-04-02", "symbol": "BBB", "instrument_type": "equity", "quantity": -100, "price": 85, "fees": 1},
    ]}))
    nav = float(500 * last["AAA"] + 300 * last["BBB"])
    (profile / "funds.json").write_text(json.dumps({"funds": [{"fund": "f", "limits": {"gross": {"warn": 1.2, "block": 1.5}},
        "books": [{"name": "eq", "pm": None, "nav": nav, "limits": {"single_name": {"warn": 0.6, "block": 0.8}}}]}]}))
    yield server, last, nav, calls
    server._cache.clear()


def test_get_ledger_builds_positions_from_fills(engine):
    server, last, _, _ = engine
    reply = server.get_ledger("eq")
    assert "error" not in reply, reply
    lots = {r["key"]: r for r in reply["data"]["lots"]}
    assert lots["BBB"]["quantity"] == 300 and lots["BBB"]["avg_cost"] == pytest.approx(80)
    assert lots["BBB"]["realized_net"] == pytest.approx(499)
    assert lots["AAA"]["unrealized"] == pytest.approx(500 * (last["AAA"] - 90), rel=1e-6)
    assert reply["data"]["reconcile"] == [] and reply["data"]["duplicates"] == []
    assert server.get_ledger("nope")["error"] == "not_found"


def test_check_limits_reads_the_funds_limits_and_judges_a_trade(engine):
    server, last, nav, calls = engine
    reply = server.check_limits("eq")
    assert "error" not in reply, reply
    d = reply["data"]
    assert d["nav"] == pytest.approx(nav) and d["nav_source"] == "funds.json" and d["limits_from"] == "fund f"
    rows = {r["limit"]: r for r in d["now"]}
    assert rows["gross"]["warn"] == 1.2 and rows["single_name"]["block"] == 0.8
    assert d["limits"]["sizing"]["max_weight"] == 0.8, "the trader's cap is the single-name block"
    assert d["verdict"] is None
    # Doubling the biggest name worsens single-name and gross past block.
    big = server.check_limits("eq", symbol="AAA", quantity=2000, price=float(last["AAA"]))
    assert big["data"]["verdict"]["decision"] == "block", big["data"]
    # Selling some of it reduces every figure: allowed.
    cut = server.check_limits("eq", symbol="AAA", quantity=-200)
    assert cut["data"]["verdict"]["decision"] == "ok"
    # A new name needs its prices: the engine fetches them.
    new = server.check_limits("eq", symbol="DDD", quantity=10, theme="tech")
    assert "error" not in new and ["AAA", "BBB", "DDD"] in calls
    assert server.check_limits("total")["error"] == "not_found"


def test_check_limits_judges_the_traded_name_not_only_the_largest(engine, tmp_path):
    """AAA is already past its single-name block; buying BBB past that block
    too must still be refused (the book's own row shows only AAA)."""
    server, last, nav, _ = engine
    wide = {k: {"warn": 50.0, "block": 60.0} for k in ("var_99_1d", "stress_loss", "gross", "net", "drawdown")}
    funds = {"funds": [{"fund": "f", "limits": wide, "books": [{"name": "eq", "pm": None, "nav": nav, "limits": {
        "single_name": {"warn": 0.2, "block": 0.3}, "sector_net": {"warn": 5.0, "block": 6.0}}}]}]}
    (tmp_path / ".agents/user/profile/funds.json").write_text(json.dumps(funds))
    server._cache.clear()
    aaa = 500 * last["AAA"] / nav
    bbb = 300 * last["BBB"] / nav
    assert aaa > 0.3 and bbb < aaa, (aaa, bbb)
    # Enough BBB to pass 30% of NAV but stay below AAA.
    qty = int(((0.3 + aaa) / 2 - bbb) * nav / last["BBB"]) + 1
    if bbb >= 0.3:
        qty = int((aaa - bbb) * nav / last["BBB"] / 2) + 1
    v = server.check_limits("eq", symbol="BBB", quantity=qty, price=float(last["BBB"]))["data"]["verdict"]
    assert v["decision"] == "block" and any("(BBB)" in r for r in v["reasons"]), v
    # Selling BBB is fine, even though AAA stays past block.
    assert server.check_limits("eq", symbol="BBB", quantity=-50)["data"]["verdict"]["decision"] == "ok"


def test_get_performance_reads_the_rate_or_says_it_cannot(engine, monkeypatch):
    pytest.importorskip("quantstats")
    import numpy as np
    import pandas as pd

    server, *_ = engine
    _, qk = server._modules()
    idx = pd.bdate_range("2026-01-02", periods=200)
    rng = np.random.default_rng(5)
    rows = [[d.date().isoformat(), 1_000_000, float(x)] for d, x in zip(idx, rng.normal(400, 8000, len(idx)))]
    profile = server._profile_file("positions.json").parent
    (profile / "pnl.json").write_text(json.dumps({"portfolios": [{"name": "eq", "columns": ["date", "gross_exposure", "pnl"], "rows": rows}]}))
    spy = pd.DataFrame({"SPY": 100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx)))}, index=idx)

    def closes(symbols, start, end=None):
        if symbols == ["^IRX"]:
            raise ConnectionError("Yahoo down")
        return spy

    monkeypatch.setattr(qk, "closes", closes)
    reply = server.get_performance("eq")
    assert reply["error"] == "upstream_error" and "pass rf" in reply["detail"]
    given = server.get_performance("eq", rf=0.04)
    assert "error" not in given and given["data"]["rf"] == 0.04 and given["data"]["rf_source"] == "given"
    monkeypatch.setattr(qk, "risk_free_rate", lambda: (0.0392, "2026-12-24"))
    auto = server.get_performance("eq")
    assert auto["data"]["rf_source"] == "^IRX close 2026-12-24"
    assert auto["data"]["stats"]["sharpe"] > given["data"]["stats"]["sharpe"]


def _three_names(server, last, single_block):
    profile = server._profile_file("positions.json").parent
    (profile / "positions.json").write_text(json.dumps({"portfolios": [{"name": "eq", "fund": "f", "positions": [
        {"symbol": "AAA", "instrument_type": "equity", "quantity": 500, "theme": "tech"},
        {"symbol": "BBB", "instrument_type": "equity", "quantity": 300, "theme": "energy"},
        {"symbol": "CCC", "instrument_type": "equity", "quantity": 50, "theme": "tech"},
    ]}]}))
    nav = float(500 * last["AAA"] + 300 * last["BBB"] + 50 * last["CCC"])
    (profile / "funds.json").write_text(json.dumps({"funds": [{"fund": "f", "books": [{"name": "eq", "pm": None, "nav": nav,
        "limits": {"single_name": {"warn": single_block - 0.05, "block": single_block}, "sector_net": {"warn": 0.7, "block": 0.75}}}]}]}))
    server._cache.clear()
    return nav


def test_optimize_book_keeps_the_limits_and_drafts_orders(engine, monkeypatch):
    pytest.importorskip("riskfolio")
    pytest.importorskip("pypfopt")
    server, last, _, _ = engine
    monkeypatch.setattr(server, "_market_caps", lambda syms, fb: ({s: 1e9 for s in syms}, "test caps"))
    _three_names(server, last, 0.45)
    reply = server.optimize_book("eq", rf=0.04)
    assert "error" not in reply, reply
    d = reply["data"]
    assert d["universe"] == ["AAA", "BBB", "CCC"] and d["rf_source"] == "given"
    assert d["caps"]["max_weight"] == pytest.approx(0.45) and d["caps"]["theme_cap"] == pytest.approx(0.75)
    for m in ("black_litterman", "hrp", "min_cvar"):
        r = d["methods"][m]
        assert "error" not in r, (m, r)
        assert sum(r["weights"].values()) == pytest.approx(1.0, abs=1e-4)
        assert max(r["weights"].values()) <= 0.45 + 1e-4, m
        assert r["weights"].get("AAA", 0) + r["weights"].get("CCC", 0) <= 0.75 + 1e-4, m
        assert r["verdict"]["decision"] in ("ok", "warn", "block") and r["limits_after"]
        for o in r["orders"]:
            assert o["side"] in ("buy", "sell") and o["quantity"] > 0 and float(o["quantity"]).is_integer()
    # Same inputs, same weights.
    again = server.optimize_book("eq", rf=0.04)["data"]["methods"]
    assert again["hrp"]["weights"] == d["methods"]["hrp"]["weights"]
    assert again["min_cvar"]["weights"] == d["methods"]["min_cvar"]["weights"]
    assert server.optimize_book("eq", methods=["magic"])["error"] == "invalid_argument"
    assert server.optimize_book("total")["error"] == "not_found"


def test_optimize_book_never_loosens_a_cap(engine, monkeypatch):
    pytest.importorskip("riskfolio")
    pytest.importorskip("pypfopt")
    server, last, _, _ = engine
    monkeypatch.setattr(server, "_market_caps", lambda syms, fb: ({s: 1e9 for s in syms}, "test caps"))
    _three_names(server, last, 0.25)  # three names at 25% can't make 100%
    d = server.optimize_book("eq", rf=0.04)["data"]
    for m in ("black_litterman", "hrp", "min_cvar"):
        assert "error" in d["methods"][m], (m, d["methods"][m])


def test_optimize_book_reports_the_views_it_used(engine, monkeypatch):
    pytest.importorskip("pypfopt")
    server, last, _, _ = engine
    monkeypatch.setattr(server, "_market_caps", lambda syms, fb: ({s: 1e9 for s in syms}, "test caps"))
    _three_names(server, last, 0.45)

    def run(views=None, confidences=None):
        d = server.optimize_book("eq", ["black_litterman"], views, confidences, rf=0.04)["data"]
        return d["views_used"], d["methods"]["black_litterman"]

    def view(symbol, ret, conf, default):
        return {"symbol": symbol, "expected_return": ret, "confidence": conf, "confidence_default": default}

    assert run()[0] == []
    used, by_default = run({"AAA": 0.1})
    assert used == [view("AAA", 0.1, 0.5, True)]
    # The user's own 50% is not the default, though the weights are the same.
    used, given = run({"AAA": 0.1}, [0.5])
    assert used == [view("AAA", 0.1, 0.5, False)]
    assert "error" not in given and given["weights"] == by_default["weights"]
    used, mixed = run({"AAA": 0.1, "BBB": 0.05}, [0.8, None])
    assert "error" not in mixed, mixed
    assert used == [view("AAA", 0.1, 0.8, False), view("BBB", 0.05, 0.5, True)]
    # A run that failed used no views.
    used, failed = run({"AAA": 0.1, "BBB": 0.05}, [0.8])
    assert used == [] and "1 confidences for 2 views" in failed["error"]


def test_optimize_book_reports_no_views_without_black_litterman(engine):
    pytest.importorskip("riskfolio")
    server, last, _, _ = engine
    _three_names(server, last, 0.45)
    d = server.optimize_book("eq", ["hrp"], {"AAA": 0.1}, rf=0.04)["data"]
    assert "error" not in d["methods"]["hrp"] and d["views_used"] == []


def test_it_starts_the_way_the_backend_launches_it(tmp_path):
    """Launched as mcp.json says (a script, its bundle as sys.path[0], no
    repo root on the path), it imports and lists its tools over stdio."""
    import os
    import subprocess
    import sys
    import threading

    root = PLUGIN.parents[4]
    args = json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]["nyu_risk_engine"]["args"]
    script = root / args[2]
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    log = tmp_path / "stderr.txt"
    with log.open("w") as err, subprocess.Popen(
        [sys.executable, str(script)], cwd=tmp_path, env=env, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
    ) as proc:
        # stdin stays open until the answer: closing it ends the server, which
        # may then exit before it has replied.
        timer = threading.Timer(60, proc.kill)
        timer.start()
        try:
            try:
                proc.stdin.write("".join(json.dumps(m) + "\n" for m in msgs))
                proc.stdin.flush()
            except BrokenPipeError:
                pass  # it died at import: its stderr says why, below
            replies = (json.loads(line) for line in proc.stdout if line.strip().startswith("{"))
            listed = next((r for r in replies if r.get("id") == 2), None)
        finally:
            timer.cancel()
            proc.kill()
    assert listed, log.read_text()[-2000:]
    assert {t["name"] for t in listed["result"]["tools"]} == TOOLS
