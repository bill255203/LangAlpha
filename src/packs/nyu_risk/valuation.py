"""One book priced: run as a program, JSON on stdin and stdout.

The dashboard's route needs the figures the risk-dashboard skill computes, and
``refresh.py`` imports its siblings by bare name from its own folder and
downloads through yfinance, which shares state between threads. A process of
its own keeps both, and the seconds of pandas, out of the server's
(``portfolio_view.value_book`` starts it with ``python -I``).

stdin:  {"name", "positions": <positions.json payload>, "trades": <trades.json text>,
         "trade": <one trades.json row, optional>, "theme": <its theme, optional>}
stdout: {"figures": <the fields the limits and the widget read>, "expired": [key],
         "lots": [{"key", "quantity", "unrealized"}],
         "after": <figures with "trade" applied, only when one was given>,
         "problems": [str] (the trade does not parse; only when one was given)}

With a trade, both books are priced on one download, the way the risk engine's
``check_limits`` prices them (``approvals`` checks a fill on the server).
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

SCRIPTS = (
    Path(__file__).resolve().parent
    / "plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts"
)
_HOLDING = (
    "key", "symbol", "underlying", "instrument_type", "quantity", "currency",
    "price", "price_source", "market_value", "exposure", "theme",
)


def _figures(refresh, name, held, md):
    full = refresh.compute_portfolio(name, held, md)
    return {
        "summary": full["summary"],
        "holdings": [{k: h.get(k) for k in _HOLDING} for h in full["holdings"]],
        "by_theme": full["by_theme"],
        "var": full["var"],
        "stress": [
            {k: s.get(k) for k in ("id", "pnl", "excluded")} for s in full["stress"]
        ],
        "gaps": full["gaps"],
    }


def main() -> None:
    # A library that prints must not land in the answer.
    out, sys.stdout = sys.stdout, sys.stderr
    sys.path.insert(0, str(SCRIPTS))
    import history
    import ledger
    import positions
    import refresh

    asked = json.load(sys.stdin)
    name = asked["name"]
    books, expired = positions.parse_book(asked["positions"])
    held = books[name]
    extra: dict = {}
    after_held = None
    if asked.get("trade") is not None:
        trade, problems = history.parse_trade(asked["trade"], "trade", today=date.today())
        extra = {"after": None, "problems": [": ".join(p) for p in problems]}
        if not problems:
            payload = ledger.apply_to_positions(asked["positions"], trade, asked.get("theme") or "")
            after_held = positions.parse_book(payload)[0].get(name, [])
    figures = None
    if held or after_held:
        md = refresh.fetch_market_data(held + (after_held or []), factors=False)
        if held:
            figures = _figures(refresh, name, held, md)
        if after_held:
            extra["after"] = _figures(refresh, name + "+trade", after_held, md)
    prices = {h["key"]: h["price"] for h in (figures or {}).get("holdings", [])}
    lots = ledger.mark(ledger.build(history.parse_trades(json.loads(asked["trades"]))), prices)
    json.dump(
        {
            "figures": figures,
            "expired": [e.removeprefix(f"{name}: ").removesuffix(" expired") for e in expired],
            # Without the book each lot is in: a fund's total must not tell.
            "lots": [
                {k: lot[k] for k in ("key", "quantity", "unrealized")}
                for lot in lots
                if abs(lot["quantity"]) > 1e-9
            ],
            **extra,
        },
        out,
    )


if __name__ == "__main__":
    main()
