"""The risk figures, on synthetic prices: no network."""

from __future__ import annotations

import json
import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

AS_OF = date(2026, 12, 18)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------


def test_historical_var_es(rf):
    pnl = np.arange(-50, 50, dtype=float)  # 100 equally likely days
    var, es = rf.historical_var_es(pnl, 0.99)
    assert var == pytest.approx(-np.quantile(pnl, 0.01))
    assert es == pytest.approx(50.0)
    assert es >= var
    assert all(math.isnan(x) for x in rf.historical_var_es(np.array([np.nan]), 0.99))


def test_concentration(rf):
    c = rf.concentration({"a": 50.0, "b": -30.0, "c": 20.0})
    assert c["top5_weight"] == pytest.approx(1.0)
    assert c["effective_n"] == pytest.approx(1 / (0.25 + 0.09 + 0.04))
    six = rf.concentration({str(i): 1.0 for i in range(10)})
    assert six["top5_weight"] == pytest.approx(0.5)
    assert six["effective_n"] == pytest.approx(10.0)


def test_black_scholes_parity_and_greeks(rf):
    s, k, t, r, vol = 100.0, 105.0, 0.5, 0.04, 0.25
    call = float(rf.bs_price(s, k, t, r, vol, "C"))
    put = float(rf.bs_price(s, k, t, r, vol, "P"))
    assert call - put == pytest.approx(s - k * math.exp(-r * t), abs=1e-9)
    g = rf.bs_greeks(s, k, t, r, vol, "C")
    h = 1e-3
    up, dn = (float(rf.bs_price(x, k, t, r, vol, "C")) for x in (s + h, s - h))
    assert g["delta"] == pytest.approx((up - dn) / (2 * h), rel=1e-5)
    assert g["gamma"] == pytest.approx((up - 2 * call + dn) / h**2, rel=1e-3)
    v_up = float(rf.bs_price(s, k, t, r, vol + h, "C"))
    assert g["vega"] == pytest.approx((v_up - call) / h, rel=1e-2)
    t_dn = float(rf.bs_price(s, k, t - h, r, vol, "C"))
    assert g["theta"] == pytest.approx((t_dn - call) / h, rel=1e-2)
    # Scaled per vol point and per day.
    scaled = rf.option_greeks(s, k, t, r, vol, "C", today=AS_OF)
    assert scaled["vega"] == pytest.approx(g["vega"] / 100, rel=1e-3)
    assert scaled["theta"] == pytest.approx(g["theta"] / 365, rel=2e-2)


def test_quantlib_matches_closed_form(rf):
    pytest.importorskip("QuantLib")
    s, k, r, vol = 100.0, 95.0, 0.03, 0.3
    t = 91 / 365
    ql = rf.quantlib_greeks(s, k, t, r, vol, "P", today=AS_OF)
    cf = rf.bs_greeks(s, k, t, r, vol, "P")
    for key in ("price", "delta", "gamma", "vega"):
        assert ql[key] == pytest.approx(cf[key], rel=1e-4), key


def test_expired_option_is_intrinsic(rf):
    assert float(rf.bs_price(110.0, 100.0, 0.0, 0.0, 0.2, "C")) == 10.0
    assert rf.bs_greeks(90.0, 100.0, 0.0, 0.0, 0.2, "P")["delta"] == -1.0


def test_implied_vol_round_trip(rf):
    price = float(rf.bs_price(50.0, 55.0, 0.25, 0.04, 0.42, "P"))
    assert rf.implied_vol(price, 50.0, 55.0, 0.25, 0.04, "P") == pytest.approx(0.42, abs=1e-5)
    assert rf.implied_vol(0.0001, 50.0, 30.0, 0.25, 0.04, "P") is not None
    assert rf.implied_vol(1.0, 50.0, 60.0, 0.25, 0.04, "P") is None  # below intrinsic


def test_beta_duration_and_window(rf):
    rng = np.random.default_rng(0)
    x = pd.Series(rng.normal(0, 0.01, 500))
    assert rf.regression_beta(1.5 * x + rng.normal(0, 1e-4, 500), x) == pytest.approx(1.5, rel=1e-2)
    assert rf.regression_beta(x[:5], x[:5]) is None
    yields = pd.Series(4.0 + np.cumsum(rng.normal(0, 0.05, 500)))  # percent
    bond = -7.0 * yields.diff() / 100.0
    assert rf.empirical_duration(bond, yields) == pytest.approx(7.0, rel=1e-6)
    assert rf.window_return(pd.Series([100.0, 90.0, np.nan, 80.0])) == pytest.approx(-0.2)
    assert rf.window_return(pd.Series([np.nan])) is None


# ---------------------------------------------------------------------------
# A whole book on synthetic prices
# ---------------------------------------------------------------------------


def _market(rf, n=300, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-18", periods=n)
    spy_r = rng.normal(0.0004, 0.01, n)
    spy_r[0] = 0.0
    tnx = 4.0 + np.cumsum(rng.normal(0, 0.04, n))
    proxy_r = -6.0 * np.diff(tnx, prepend=tnx[0]) / 100.0
    closes = pd.DataFrame(
        {
            "SPY": 500 * np.cumprod(1 + spy_r),
            "AAA": 100 * np.cumprod(1 + 2 * spy_r),  # beta 2, no noise
            "BBB": 50 * np.cumprod(1 + spy_r),
            "BNDX": 90 * np.cumprod(1 + proxy_r),
            "EURUSD=X": np.full(n, 1.10),
            "EUROSTK": 20 * np.cumprod(1 + spy_r),
            "^TNX": tnx,
            "^IRX": np.full(n, 4.0),
        },
        index=idx,
    )
    windows = {
        "gfc_2008": pd.DataFrame(
            {"SPY": [100.0, 60.0], "BBB": [10.0, 5.0]}, index=pd.to_datetime(["2008-09-12", "2008-11-20"])
        ),
    }
    return closes, windows


def _book(rf):
    P = rf.Position
    return [
        P("t", "AAA", "equity", 1000),
        P("t", "BBB", "equity", -2000),
        P("t", "ES=F", "future", 1, multiplier=50.0, proxy="SPY"),
        P("t", "UST", "bond", 100000, multiplier=0.01, proxy="BNDX", mark_price=99.0, duration=6.0),
        P("t", "PRIV", "other", 1, mark_price=5000.0),
        P("t", "CASH", "cash", 10000, mark_price=1.0),
        P("t", "EUROSTK", "equity", 100, currency="EUR"),
    ]


SCENARIOS = [
    {"id": "gfc_2008", "name": "GFC", "kind": "historical", "start": "2008-09-12", "end": "2008-11-20"},
    {"id": "rates_up_100bp", "name": "Rates", "kind": "rates_shock", "shock_bp": 100},
    {"id": "equity_down_20", "name": "Eq", "kind": "equity_shock", "shock": -0.20},
]


def test_linear_book(rf):
    closes, windows = _market(rf)
    md = rf.MarketData(as_of=AS_OF, closes=closes, windows=windows, risk_free=0.04)
    out = rf.compute_portfolio("t", _book(rf), md, scenarios=SCENARIOS)
    json.dumps(out, allow_nan=False)  # NaN never reaches the file
    s = out["summary"]
    last = closes.iloc[-1]
    expo = {
        "AAA": 1000 * last["AAA"],
        "BBB": -2000 * last["BBB"],
        "ES=F": 50 * last["SPY"],
        "UST": 100000 * 0.01 * 99.0,
        "PRIV": 5000.0,
        "EUROSTK": 100 * last["EUROSTK"] * 1.10,
    }
    assert s["gross_exposure"] == pytest.approx(sum(abs(v) for v in expo.values()), rel=1e-6)
    assert s["net_exposure"] == pytest.approx(sum(expo.values()), rel=1e-6)
    by_key = {h["key"]: h for h in out["holdings"]}
    assert by_key["CASH"]["exposure"] == 0 and by_key["CASH"]["market_value"] == 10000
    assert by_key["ES=F"]["market_value"] == 0 and by_key["ES=F"]["notional"] == pytest.approx(expo["ES=F"])
    assert by_key["AAA"]["beta"] == pytest.approx(2.0, rel=1e-6)
    assert by_key["BBB"]["beta"] == pytest.approx(1.0, rel=1e-6)
    assert by_key["PRIV"]["pnl_1d"] is None and not s["pnl_1d_complete"]
    assert any(g["symbol"] == "PRIV" for g in out["gaps"])
    assert sum(abs(h["weight"] or 0) for h in out["holdings"]) == pytest.approx(1.0)
    assert s["prices_as_of"] == "2026-12-18"
    # Correlation is between price series: ES=F is SPY's, the bond is its proxy's.
    syms = out["correlation"]["symbols"]
    assert sorted(syms) == ["AAA", "BBB", "BNDX", "EUROSTK", "SPY"]
    assert len(out["correlation"]["matrix"]) == len(syms)

    # VaR: the linear book's replayed P&L, by hand.
    rets = closes.pct_change()
    sample = (
        expo["AAA"] * rets["AAA"] + expo["BBB"] * rets["BBB"] + expo["ES=F"] * rets["SPY"]
        + expo["UST"] * rets["BNDX"] + expo["EUROSTK"] * rets["EUROSTK"]
    ).iloc[1:]
    var, es = rf.historical_var_es(sample.values, 0.99)
    assert s["var_99_1d"] == pytest.approx(var, rel=1e-6)
    assert s["es_99_1d"] == pytest.approx(es, rel=1e-6)
    assert out["var"]["observations"] == len(sample)

    stress = {x["id"]: x for x in out["stress"]}
    # Equity -20%: exposure x beta x shock; the bond's beta to SPY is ~0.
    eq = stress["equity_down_20"]
    expected = sum(by_key[k]["exposure"] * by_key[k]["beta"] * -0.2 for k in expo if k != "PRIV")
    assert eq["pnl"] == pytest.approx(expected, rel=1e-6)
    # Rates +100bp is checked on its own below; here it only has to price.
    assert "PRIV" in stress["rates_up_100bp"]["excluded"]
    # Historical: BBB replayed (-50%), others beta x SPY (-40%).
    gfc = stress["gfc_2008"]
    assert "AAA" in gfc["beta_proxied"] and "BBB" not in gfc["beta_proxied"]
    assert gfc["benchmark_move"] == pytest.approx(-0.4)
    rows = {r["key"]: r for r in gfc["worst_positions"]}
    if "BBB" in rows:
        assert rows["BBB"]["move"] == pytest.approx(-0.5)
    assert "PRIV" in gfc["excluded"]


def test_rates_shock_uses_duration_column(rf):
    closes, _ = _market(rf)
    md = rf.MarketData(as_of=AS_OF, closes=closes)
    bond = rf.Position("t", "UST", "bond", 100000, multiplier=0.01, proxy="BNDX", mark_price=99.0, duration=6.0)
    proxy_only = rf.Position("t", "BNDX", "etf", 1000)
    out = rf.compute_portfolio("t", [bond, proxy_only], md, scenarios=SCENARIOS[1:2])
    rows = {r["key"]: r for r in out["stress"][0]["worst_positions"]}
    assert rows["UST"]["method"] == "duration column"
    assert rows["UST"]["pnl"] == pytest.approx(-6.0 * 0.01 * 99000.0)
    # Without the column the duration is read from the proxy's moves against the 10Y.
    assert rows["BNDX"]["method"] == "empirical rate beta vs 10Y"
    assert rows["BNDX"]["move"] == pytest.approx(-0.06, rel=1e-6)


def test_option_book(rf):
    closes, _ = _market(rf)
    spot = closes["AAA"].iloc[-1]
    strike = round(float(spot))
    expiry = date(2027, 3, 19)
    t = (expiry - AS_OF).days / 365
    price = float(rf.bs_price(spot, strike, t, 0.04, 0.35, "C"))
    opt = rf.Position("t", "AAA C", "option", 10, strike=float(strike), expiry=expiry, right="C",
                      underlying="AAA", multiplier=100.0)
    quotes = {opt.key: rf.OptionQuote(last=price, bid=0.0, ask=0.0, iv=0.0156)}  # closed market
    md = rf.MarketData(as_of=AS_OF, closes=closes, options=quotes, risk_free=0.04)
    out = rf.compute_portfolio("t", [opt], md, scenarios=SCENARIOS[2:])
    h = out["holdings"][0]
    # Yahoo's placeholder IV is ignored; the IV is implied from the last trade.
    assert h["iv_source"] == "implied from last trade (yfinance)"
    assert h["iv"] == pytest.approx(0.35, abs=1e-4)
    assert h["market_value"] == pytest.approx(10 * 100 * price)
    assert h["exposure"] == pytest.approx(h["delta"] * spot * 1000, rel=1e-6)
    assert 0 < h["delta"] < 1 and h["gamma"] > 0 and h["vega"] > 0 and h["theta"] < 0
    assert out["greeks"]["delta_dollars"] == pytest.approx(h["exposure"])
    # Equity -20% revalues the call at beta-moved spot (beta 2 => -40%).
    new = float(rf.bs_price(spot * 0.6, strike, t, 0.04, h["iv"], "C"))
    assert out["stress"][0]["pnl"] == pytest.approx(1000 * (new - price), rel=1e-6)
    assert out["summary"]["var_99_1d"] > 0


def test_missing_price_is_a_gap_not_a_guess(rf):
    closes, _ = _market(rf)
    md = rf.MarketData(as_of=AS_OF, closes=closes)
    out = rf.compute_portfolio("t", [rf.Position("t", "NOPE", "equity", 10)], md, scenarios=[])
    h = out["holdings"][0]
    assert h["exposure"] is None and h["price"] is None
    assert out["gaps"][0]["symbol"] == "NOPE"
    assert out["summary"]["gross_exposure"] == 0


def test_run_writes_every_file(rf, tmp_path, monkeypatch):
    closes, windows = _market(rf)
    source = tmp_path / "positions.json"
    source.write_text(json.dumps({"portfolios": [
        {"name": "alpha", "positions": [
            {"symbol": "AAA", "instrument_type": "equity", "quantity": 10, "strategy": "s1", "theme": "t1"},
            {"symbol": "AAA 2026-01-16 100C", "instrument_type": "option", "quantity": 1, "strike": 100,
             "expiry": "2026-01-16", "right": "C", "underlying": "AAA"},
        ]},
        {"name": "beta", "positions": [
            {"symbol": "AAA", "instrument_type": "equity", "quantity": 5, "strategy": "s2", "theme": "t1"},
            {"symbol": "BBB", "instrument_type": "equity", "quantity": -3, "strategy": "s2", "theme": "t2"},
        ]},
    ]}))
    monkeypatch.setattr(rf, "fetch_market_data", lambda positions, today=None: rf.MarketData(
        as_of=AS_OF, closes=closes, windows=windows, risk_free=0.04))
    out = tmp_path / "data"
    rf.run(source, out, today=AS_OF)
    names = sorted(p.name for p in out.iterdir())
    assert names == ["alpha.json", "beta.json", "risk.json", "total.json"]
    risk = json.loads((out / "risk.json").read_text())
    assert risk["portfolios"] == ["alpha", "beta"] and "as_of" in risk
    # The expired call is kept in the file and left out of the numbers.
    assert risk["expired"] == ["alpha: AAA 2026-01-16 100C expired"]
    total = json.loads((out / "total.json").read_text())
    aaa = next(h for h in total["holdings"] if h["key"] == "AAA")
    assert aaa["quantity"] == 15 and aaa["strategy"] == "multiple"
    assert total["summary"]["n_positions"] == 2


def test_fixed_scenarios(rf):
    ids = [s["id"] for s in rf.SCENARIOS]
    assert 3 <= len(ids) <= 5 and len(set(ids)) == len(ids)
    for s in rf.SCENARIOS:
        if s["kind"] == "historical":
            assert date.fromisoformat(s["start"]) < date.fromisoformat(s["end"])
    assert rf.PARAMS["confidence"] == 0.99 and rf.PARAMS["lookback"] == "2y"


def test_history_one_symbol_keeps_ticker_level(rf, monkeypatch):
    """Current yfinance keeps the ticker level for one symbol under group_by="ticker"."""
    import sys
    import types

    idx = pd.date_range("2026-01-02", periods=3, freq="B")
    frames = {
        "multi": pd.DataFrame({("SPY", "Close"): [1.0, 2.0, 3.0]}, index=idx),
        "flat": pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=idx),
    }
    for shape, frame in frames.items():
        monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=lambda *a, f=frame, **k: f))
        out = rf._history_yf(["SPY"], "2026-01-01", "2026-01-10")
        assert list(out["SPY"]) == [1.0, 2.0, 3.0], shape


def test_factor_regression_recovers_known_betas(rf):
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2025-01-01", periods=400)
    factors = pd.DataFrame(rng.normal(0, 0.01, (400, 3)), index=idx, columns=["Mkt-RF", "SMB", "Mom"])
    y = 0.0002 + factors @ np.array([1.2, -0.4, 0.3]) + rng.normal(0, 0.002, 400)
    fit = rf.factor_regression(pd.Series(y, index=idx), factors)
    assert fit["betas"]["Mkt-RF"] == pytest.approx(1.2, abs=0.05)
    assert fit["betas"]["SMB"] == pytest.approx(-0.4, abs=0.05)
    assert fit["t_stats"]["Mkt-RF"] > 20 and fit["r2"] > 0.9
    assert fit["alpha_annual"] == pytest.approx(0.05, abs=0.05)
    assert rf.factor_regression(pd.Series(y[:30], index=idx[:30]), factors) is None


def test_parse_french_csv(rf):
    text = (
        "This file was created by using the 202610 CRSP database.\n\n"
        ",Mkt-RF,SMB,HML,RMW,CMA,RF\n"
        "20261029,   0.50,  -0.10,    0.20,    0.00,   -0.30,    0.02\n"
        "20261030,  -1.93,    0.38,    1.35,    2.26,    0.98,    0.02\n\n"
        " Annual Factors: January-December\n,Mkt-RF,SMB\n  2025,  12.0, 1.0\n"
    )
    f = rf.parse_french_csv(text)
    assert list(f.columns[:2]) == ["Mkt-RF", "SMB"] and len(f) == 2
    assert f.loc["2026-10-30", "HML"] == pytest.approx(0.0135)
    mom = rf.parse_french_csv("notes\n,Mom\n20261030,  -1.09\n")
    assert list(mom.columns) == ["Mom"]


# ---------------------------------------------------------------------------
# Themes: written, else Yahoo's sector
# ---------------------------------------------------------------------------


def test_an_untagged_stock_takes_its_yahoo_sector(rf):
    """A theme written on the position wins; an untagged stock (or an
    option, through its underlying) takes Yahoo's sector; one with neither
    is listed among the gaps, never silently left out."""
    closes, _ = _market(rf)
    P = rf.Position
    spot = float(closes["AAA"].iloc[-1])
    book = [
        P("t", "AAA", "equity", 100),                       # Yahoo: Technology
        P("t", "BBB", "equity", 100, theme=" technology "),  # written, other spelling
        P("t", "AAA C", "option", 1, strike=round(spot), expiry=date(2027, 3, 19), right="C",
          underlying="AAA", multiplier=100.0),
        P("t", "EUROSTK", "equity", 10, currency="EUR"),    # Yahoo has none
        P("t", "BNDX", "etf", 10),                          # ETFs take no sector
    ]
    md = rf.MarketData(as_of=AS_OF, closes=closes, risk_free=0.04,
                       sectors={"AAA": "Technology", "EUROSTK": None})
    out = rf.compute_portfolio("t", book, md, scenarios=[])
    by_key = {h["key"]: h for h in out["holdings"]}
    assert (by_key["AAA"]["theme"], by_key["AAA"]["theme_source"]) == ("Technology", "yahoo sector")
    opt = next(h for h in out["holdings"] if h["instrument_type"] == "option")
    assert opt["theme"] == "Technology"
    # Case and spacing don't make a second industry; the first spelling names it.
    assert by_key["BBB"]["theme"] == "Technology" and by_key["BBB"]["theme_source"] == "manual"
    assert set(out["by_theme"]) == {"Technology", "(none)"}
    gap = next(g for g in out["gaps"] if "no Yahoo sector" in g["issue"])
    assert gap["symbol"] == "EUROSTK", "the ETF is not reported: it has no sector by design"


def test_sectors_come_from_the_tools_then_yfinance(rf, monkeypatch):
    calls = []

    def tools(sym):
        calls.append(("tools", sym))
        if sym == "AAA":
            return "Technology"
        raise ImportError("no tools here")

    def yf(sym):
        calls.append(("yf", sym))
        return {"BBB": "Energy"}.get(sym)

    monkeypatch.setattr(rf, "_sector_tools", tools)
    monkeypatch.setattr(rf, "_sector_yf", yf)
    assert rf.fetch_sectors(["AAA", "BBB", "SPY"]) == {"AAA": "Technology", "BBB": "Energy", "SPY": None}
    assert ("yf", "AAA") not in calls


@pytest.mark.parametrize(
    ("themes", "merged"),
    [
        (["Tech", " tech"], "Tech"),
        (["Tech", "tech", " TECH "], "Tech"),
        (["", "Energy"], "Energy"),
        (["", ""], ""),
        # Never a made-up industry called "multiple", in whatever order.
        (["Tech", "Energy"], ""),
        (["Tech", "Energy", "Tech"], ""),
        (["Tech", "Tech", "Energy"], ""),
        (["Tech", "Energy", "Health"], ""),
        (["Tech", "Energy", ""], ""),
    ],
)
def test_a_contract_across_books_keeps_only_an_agreed_theme(rf, themes, merged):
    books = [rf.Position(f"b{i}", "AAA", "equity", 10, theme=t) for i, t in enumerate(themes)]
    (p,) = rf._distinct(books)
    assert (p.theme, p.quantity) == (merged, 10 * len(themes))
