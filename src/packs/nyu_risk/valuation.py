"""One book priced: run as a program, JSON on stdin and stdout.

The dashboard's route needs the figures the risk-dashboard skill computes, and
``refresh.py`` imports its siblings by bare name from its own folder and
downloads through yfinance, which shares state between threads. A process of
its own keeps both, and the seconds of pandas, out of the server's
(``portfolio_view.value_book`` starts it with ``python -I``).

stdin:  {"name", "positions": <positions.json payload>, "trades": <trades.json text>}
stdout: {"figures": <the fields the limits and the widget read>, "expired": [key],
         "lots": [{"key", "quantity", "unrealized"}]}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = (
    Path(__file__).resolve().parent
    / "plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts"
)
_HOLDING = (
    "key", "symbol", "underlying", "instrument_type", "quantity", "currency",
    "price", "price_source", "market_value", "exposure",
)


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
    figures = None
    if held:
        md = refresh.fetch_market_data(held, factors=False)
        full = refresh.compute_portfolio(name, held, md)
        figures = {
            "summary": full["summary"],
            "holdings": [{k: h.get(k) for k in _HOLDING} for h in full["holdings"]],
            "by_theme": full["by_theme"],
            "var": full["var"],
            "stress": [
                {k: s.get(k) for k in ("id", "pnl", "excluded")} for s in full["stress"]
            ],
            "gaps": full["gaps"],
        }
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
        },
        out,
    )


if __name__ == "__main__":
    main()
