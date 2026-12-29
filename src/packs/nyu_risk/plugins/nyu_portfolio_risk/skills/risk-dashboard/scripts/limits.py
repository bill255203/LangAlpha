"""Risk limits: what they are, how a book measures against them, and whether a
trade may go through.

Every limit is a share of the book's NAV with two levels: ``warn`` (tell the
PM and the risk team) and ``block`` (the trade is refused). The defaults are
provisional (暫定) until the fund sets its own; a fund sets its limits, and a
book its own on top, in ``funds.json`` (``limits`` on the fund and on each
book, ``nav`` on each book). The server checks those entries with
``parse_limits`` here, so the file and the engine agree.

    import limits
    rows = limits.check(limits.measure(figures, nav, pnl_rows), limits.effective(fund, book))
    verdict = limits.pre_trade(before_rows, after_rows, adds_risk=True)

A trade is blocked when, after it, a limit is past ``block`` and the trade
made that figure worse. A trade that reduces a breach goes through, so a PM
can always cut risk. Past the drawdown block no trade that adds gross
exposure goes through.

``limits.sizing`` holds how the trader sizes a proposal (risk per trade,
stop distance, window); its position cap is the single-name block level.
Every number here is a starting point to agree with the fund, not a rule.
"""

from __future__ import annotations

from typing import Any

#: name -> (warn, block, what it measures). Shares of NAV.
DEFAULTS: dict[str, dict[str, float]] = {
    "var_99_1d": {"warn": 0.015, "block": 0.02},
    "single_name": {"warn": 0.07, "block": 0.10},
    "sector_net": {"warn": 0.20, "block": 0.25},
    "gross": {"warn": 1.50, "block": 2.00},
    "net": {"warn": 0.40, "block": 0.50},
    "stress_loss": {"warn": 0.08, "block": 0.10},
    "drawdown": {"warn": 0.05, "block": 0.10},
}
DESCRIPTIONS = {
    "var_99_1d": "1-day 99% historical VaR",
    "single_name": "largest net exposure to one name (a stock with its options)",
    "sector_net": "largest net exposure to one theme tag",
    "gross": "gross exposure",
    "net": "net exposure, either sign",
    "stress_loss": "worst loss of the fixed stress scenarios",
    "drawdown": "fall of cumulative recorded P&L from its peak (warn: reduce; block: no new risk)",
}
NAMES = tuple(DEFAULTS)
#: How a trade proposal is sized, under ``limits.sizing``: the share of NAV
#: lost if the stop is hit, the stop's distance in daily standard deviations,
#: and the window those are measured over. The position cap is the
#: single-name block level, so the two can never disagree.
SIZING: dict[str, float] = {"risk_per_trade": 0.005, "stop_vol_mult": 2.0, "vol_window": 20}
_SIZING_BOUNDS = {"risk_per_trade": (0.0, 0.1), "stop_vol_mult": (0.0, 10.0), "vol_window": (5, 260)}
#: Every limit is a share of NAV; nothing sensible lies past this.
_MAX = 20.0
_EPS = 1e-9


def parse_limits(value: Any, where: str) -> tuple[dict[str, dict[str, float]], list[tuple[str, str]]]:
    """A ``limits`` entry checked: ``{name: {"warn": x, "block": y}}``, either
    level may be left out (the default stands). Returns (limits, problems)."""
    if value is None:
        return {}, []
    if not isinstance(value, dict):
        return {}, [(where, 'limits is {"<name>": {"warn": <share of NAV>, "block": <share>}}')]
    out: dict[str, dict[str, float]] = {}
    problems: list[tuple[str, str]] = []
    for name, levels in value.items():
        at = f"{where}.{name}"
        if name == "sizing":
            got, found = _parse_sizing(levels, at)
            problems += found
            if got:
                out["sizing"] = got
            continue
        if name not in DEFAULTS:
            problems.append((at, f"unknown limit; the limits are {', '.join(NAMES)}, and sizing"))
            continue
        if not isinstance(levels, dict) or not levels or set(levels) - {"warn", "block"}:
            problems.append((at, 'each limit is {"warn": <share of NAV>, "block": <share>}'))
            continue
        got: dict[str, float] = {}
        for level, x in levels.items():
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 < x <= _MAX:
                problems.append((f"{at}.{level}", f"a share of NAV above 0 and at most {_MAX:g} (0.1 = 10%)"))
                continue
            got[level] = float(x)
        merged = {**DEFAULTS[name], **got}
        if len(got) == len(levels) and merged["warn"] > merged["block"]:
            problems.append((at, "warn must not be above block"))
            continue
        out[name] = got
    return out, problems


def _parse_sizing(value: Any, where: str) -> tuple[dict[str, float], list[tuple[str, str]]]:
    if not isinstance(value, dict):
        return {}, [(where, 'sizing is {"risk_per_trade": 0.005, "stop_vol_mult": 2, "vol_window": 20}')]
    out: dict[str, float] = {}
    problems = []
    for k, x in value.items():
        if k not in SIZING:
            problems.append((f"{where}.{k}", f"unknown; sizing has {', '.join(SIZING)}"))
            continue
        lo, hi = _SIZING_BOUNDS[k]
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo < x <= hi:
            problems.append((f"{where}.{k}", f"a number above {lo:g} and at most {hi:g}"))
            continue
        if k == "vol_window" and float(x) != int(x):
            problems.append((f"{where}.{k}", "a whole number of days"))
            continue
        out[k] = int(x) if k == "vol_window" else float(x)
    return out, problems


def parse_nav(value: Any, where: str) -> tuple[float | None, list[tuple[str, str]]]:
    if value is None:
        return None, []
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None, [(where, "nav is the book's net asset value in USD, above 0")]
    return float(value), []


def effective(*layers: dict[str, dict[str, float]] | None) -> dict[str, dict[str, float]]:
    """The defaults, then each layer on top (the fund's, then the book's)."""
    out: dict[str, Any] = {k: dict(v) for k, v in DEFAULTS.items()}
    out["sizing"] = dict(SIZING)
    for layer in layers:
        for name, levels in (layer or {}).items():
            out[name].update(levels)
    for name in NAMES:  # a layer may lower block under the default warn
        out[name]["warn"] = min(out[name]["warn"], out[name]["block"])
    out["sizing"]["max_weight"] = out["single_name"]["block"]
    return out


def _name(h: dict[str, Any]) -> str:
    return (h.get("underlying") or h.get("symbol") or h.get("key") or "").upper()


def drawdown(pnl_rows: list[float] | None, nav: float) -> float | None:
    """Fall of cumulative P&L from its peak, as a share of NAV."""
    if not pnl_rows or not nav:
        return None
    cum = peak = 0.0
    for x in pnl_rows:
        cum += x or 0.0
        peak = max(peak, cum)
    return (peak - cum) / nav


def measure(
    figures: dict[str, Any], nav: float | None, pnl_rows: list[float] | None = None
) -> dict[str, Any]:
    """The book's figure for each limit, as a share of NAV, from the risk
    engine's figures (``refresh.compute_portfolio``). Without a NAV, gross
    exposure stands in, and ``nav_source`` says so; the gross limit is then
    unknown (gross over itself is always 100%), not passed."""
    s = figures.get("summary", {})
    gross = s.get("gross_exposure") or 0.0
    nav_source = "funds.json"
    assumed = not nav
    if not nav:
        nav, nav_source = gross, "assumed: gross exposure (set the book's nav in funds.json)"
    out: dict[str, Any] = {
        "nav": nav, "nav_source": nav_source, "values": {}, "detail": {},
        "by_name": {}, "by_theme": {}, "themes_of": {}, "unpriced": [],
    }
    if not nav:
        return out
    by_name: dict[str, float] = {}
    themes_of: dict[str, set[str]] = {}
    unpriced: set[str] = set()
    for h in figures.get("holdings", []):
        if h.get("theme"):
            themes_of.setdefault(_name(h), set()).add(h["theme"])
        if h.get("instrument_type") not in ("equity", "option"):
            continue
        if h.get("exposure") is None:
            unpriced.add(_name(h))
            continue
        by_name[_name(h)] = by_name.get(_name(h), 0.0) + h["exposure"]
    top_name = max(by_name, key=lambda k: abs(by_name[k]), default=None)
    themes = {k: v for k, v in figures.get("by_theme", {}).items() if k != "(none)"}
    top_theme = max(themes, key=lambda k: abs(themes[k]), default=None)
    var = (figures.get("var") or {}).get("value")
    worst = min((x.get("pnl") for x in figures.get("stress", []) if x.get("pnl") is not None), default=None)
    v = out["values"]
    v["var_99_1d"] = var / nav if var is not None else None
    v["single_name"] = abs(by_name[top_name]) / nav if top_name else 0.0
    v["sector_net"] = abs(themes[top_theme]) / nav if top_theme else 0.0
    v["gross"] = None if assumed else gross / nav
    v["net"] = abs(s.get("net_exposure") or 0.0) / nav
    v["stress_loss"] = max(0.0, -worst) / nav if worst is not None else None
    v["drawdown"] = drawdown(pnl_rows, nav)
    out["detail"] = {"single_name": top_name, "sector_net": top_theme}
    # Every name and theme, not only the largest: a trade is judged on the
    # ones it touches too (``traded_rows``).
    out["by_name"] = {k: abs(x) / nav for k, x in by_name.items()}
    out["by_theme"] = {k: abs(x) / nav for k, x in themes.items()}
    out["themes_of"] = {k: sorted(v) for k, v in themes_of.items()}
    out["unpriced"] = sorted(unpriced)
    return out


def traded_rows(
    before: dict[str, Any],
    after: dict[str, Any],
    limits: dict[str, dict[str, float]],
    names: set[str],
    themes: set[str] = frozenset(),
) -> list[dict[str, Any]]:
    """The single-name rows of the names a trade touches (a stock with its
    options) and the theme rows of their themes, before and after it, from
    two ``measure`` answers. The book's rows show only its largest name and
    theme; a trade that pushes a smaller one past a limit must not hide
    behind a larger one already there. A theme given in another case or
    spacing is the book's own spelling of it. A traded name with no price
    can't be measured: its row is ``unknown``, and ``pre_trade`` blocks."""
    names = {n.upper() for n in names if n}
    spelled = {" ".join(k.split()).casefold(): k for k in after.get("by_theme", {})}
    themes = {spelled.get(" ".join(t.split()).casefold(), t) for t in themes if t}
    themes |= {t for n in names for t in after.get("themes_of", {}).get(n, [])}
    rows = []
    for limit, keys, key in (
        ("single_name", sorted(names), "by_name"),
        ("sector_net", sorted(themes - {"", "(none)"}), "by_theme"),
    ):
        lv = limits[limit]
        for k in keys:
            value = after.get(key, {}).get(k, 0.0)
            status = "block" if value >= lv["block"] - _EPS else "warn" if value >= lv["warn"] - _EPS else "ok"
            if limit == "single_name" and k in after.get("unpriced", []):
                value, status = None, "unknown"
            rows.append({
                "limit": limit, "what": DESCRIPTIONS[limit], "value": value,
                "before": before.get(key, {}).get(k, 0.0), "warn": lv["warn"],
                "block": lv["block"], "status": status, "on": k,
            })
    return rows


def check(measured: dict[str, Any], limits: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    """One row a limit: its value, levels and status (ok, warn, block, or
    unknown when the figure is missing)."""
    rows = []
    for name in NAMES:
        value = measured.get("values", {}).get(name)
        lv = limits[name]
        status = "unknown"
        if value is not None:
            status = "block" if value >= lv["block"] - _EPS else "warn" if value >= lv["warn"] - _EPS else "ok"
        rows.append(
            {
                "limit": name,
                "what": DESCRIPTIONS[name],
                "value": value,
                "warn": lv["warn"],
                "block": lv["block"],
                "status": status,
                "on": measured.get("detail", {}).get(name),
            }
        )
    return rows


def pre_trade(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    *,
    adds_risk: bool,
    traded: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Whether a trade may go through, from the limit rows before and after it
    and the rows of the names and themes it touches (``traded_rows``).

    ``decision`` is ``block`` when a limit past its block level got worse (or
    the drawdown is past block and the trade adds gross exposure), ``warn``
    when a limit past its warn level got worse, else ``ok``."""
    was = {r["limit"]: r for r in before}
    reasons: list[str] = []
    warnings: list[str] = []
    for r in after:
        b = was.get(r["limit"], {})
        if r["limit"] == "drawdown":
            if r["value"] is None and adds_risk:
                warnings.append(
                    "drawdown could not be measured (no recorded daily P&L for this book): check it by hand"
                )
            elif r["status"] == "block" and adds_risk:
                reasons.append(f"drawdown {r['value']:.1%} of NAV is past {r['block']:.0%}: no new risk")
            elif r["status"] == "warn" and adds_risk:
                warnings.append(f"drawdown {r['value']:.1%} of NAV is past {r['warn']:.0%}: reduce risk")
            continue
        if r["value"] is None:
            if adds_risk and r["limit"] == "gross":
                warnings.append("gross can't be measured without the book's nav (set it in funds.json)")
            elif adds_risk:
                warnings.append(f"{r['limit']} could not be measured: check it by hand")
            continue
        worse = b.get("value") is None or r["value"] > b["value"] + _EPS
        if not worse:
            continue
        line = f"{r['limit']} {r['value']:.1%} of NAV"
        if r.get("on"):
            line += f" ({r['on']})"
        if r["status"] == "block":
            reasons.append(f"{line} past block {r['block']:.1%}")
        elif r["status"] == "warn":
            warnings.append(f"{line} past warn {r['warn']:.1%}")
    for r in traded or []:
        if r["status"] == "unknown":
            if adds_risk:
                reasons.append(f"{r['limit']} ({r['on']}): no price, so its size against the limit is unknown")
            continue
        if r["value"] <= r["before"] + _EPS:
            continue
        line = f"{r['limit']} {r['value']:.1%} of NAV ({r['on']})"
        if r["status"] == "block" and line + f" past block {r['block']:.1%}" not in reasons:
            reasons.append(f"{line} past block {r['block']:.1%}")
        elif r["status"] == "warn" and line + f" past warn {r['warn']:.1%}" not in warnings:
            warnings.append(f"{line} past warn {r['warn']:.1%}")
    decision = "block" if reasons else "warn" if warnings else "ok"
    return {"decision": decision, "reasons": reasons, "warnings": warnings}
