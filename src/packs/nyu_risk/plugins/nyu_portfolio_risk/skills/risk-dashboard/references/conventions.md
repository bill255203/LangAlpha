# Portfolio risk conventions

Every skill in this plugin follows these. They exist so the same question gets the same number from every skill.

## Where portfolios live

- One CSV per portfolio, in the Drive: `.agents/drive/personal/portfolios/<name>.csv`. The file name (lower-case, `a-z 0-9 _ -`) is the portfolio's name; `total` is reserved.
- No Drive in this turn (no `<drive_system>` in your prompt): the workspace's `portfolios/` folder.
- Positions come only from these CSVs. Never from the built-in holdings (`portfolio.json`, `<la-portfolio>`, `portfolio.holdings`), which have no instrument types, Greeks or strategy tags.
- No CSV yet: offer to copy the examples (`.agents/skills/risk-dashboard/examples/portfolios/*.csv`) into the Drive's `portfolios/`, or ask the user to upload theirs there.

## CSV schema

Header, exactly these columns in any order (extra columns are ignored; an optional `duration` column is read for bonds):

`symbol,instrument_type,quantity,strike,expiry,right,underlying,multiplier,strategy,theme,proxy,mark_price,currency,notes`

| Column | Rule |
|---|---|
| `instrument_type` | `equity`, `etf`, `option`, `future`, `bond`, `fx`, `crypto`, `cash`, `other` |
| `quantity` | Non-zero; negative is short. Bonds: face value. Cash: amount |
| `strike`, `expiry` (YYYY-MM-DD, future), `right` (C/P), `underlying` | Options only, all four required |
| `multiplier` | Options default 100; futures required (ES 50, ZN 1000, GC 100); bonds 0.01 when quantity is face and the price is per 100 |
| `proxy` | A Yahoo symbol whose returns stand in for an instrument Yahoo cannot price (a bond via `IEF`, a private fund via an index ETF) |
| `mark_price` | The price to value it at, when Yahoo has none or the user's mark wins. With a proxy: value from the mark, moves from the proxy. Without one: valued, but out of VaR, correlation and stress, and listed under `gaps` |
| `strategy`, `theme` | Free tags; the dashboard and reviews group by them |
| `currency` | 3 letters; non-USD lines convert through Yahoo's `<CCY>USD=X` |

`refresh.py` validates every file before it prices anything and stops with every problem by line. Fix the CSV; never work around a validation error.

## Fixed risk parameters (provisional, 暫定)

Set in `PARAMS` and `SCENARIOS` at the top of `scripts/refresh.py`; quote them, don't restate different ones.

- VaR and ES: historical simulation, 99%, 1-day, 2-year lookback, today's book replayed over past daily returns; options revalued in full with Black-Scholes at today's implied vol.
- Beta: daily returns against `SPY` over the lookback. Exposure is delta-adjusted notional (options delta × spot × contracts × multiplier, futures notional, cash none). Weights are exposure over gross.
- Greeks: implied vol from the Yahoo chain when the market is two-sided, else implied from the last trade, else 1-year realized vol (named in `iv_source`). QuantLib analytic European Black-Scholes when installed, closed form otherwise; American exercise is ignored. Vega per vol point, theta per calendar day, gamma as dollar delta change per 1% move.
- Stress: the five scenarios in `SCENARIOS` (2008 Lehman, 2020 COVID, 2022 rates, rates +100bp, equities -20%). A name with no data in a historical window moves by beta × SPY's move and is listed in `beta_proxied`. Rates +100bp uses the `duration` column, else the empirical rate beta to the 10Y yield (`^TNX`), which is noisy for equities.
- Label every VaR, ES and stress number provisional (暫定) until the methodology is agreed.

## Numbers

- Numbers come from `refresh.py` output or from code you run; never from memory or estimation. A figure you cannot compute is "n/a" with the reason, never a guess.
- Read the `gaps` list of every file you use and say what it leaves out.
- Prices are as of `summary.prices_as_of` (the last SPY close); say so when the market is open.
- Suggestions, never trades or orders.
