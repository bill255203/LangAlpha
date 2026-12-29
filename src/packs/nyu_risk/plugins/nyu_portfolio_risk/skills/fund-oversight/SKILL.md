---
name: fund-oversight
description: "Fund-level view across PMs for risk managers and management: how much of the fund's tail risk each book carries (component ES), the diversification the books give each other, capital allocation compared by current gross, inverse volatility, equal risk contribution and HRP, and answers to management questions about the fund as a whole. Triggers on fund risk, risk by PM, who carries the risk, risk contribution, marginal risk, diversification benefit, capital allocation, reallocate capital, risk budget, how is the fund doing, management question."
---

# Fund oversight

The fund as one book: which PM carries its risk, what holding the books together saves, and how capital could be split. For a risk manager who sees every book, and for management, who sees only the fund's total.

Read `.agents/skills/risk-dashboard/references/conventions.md` first, above all "Funds and access".

## Who is asking

`funds.json` gives the user's role in each fund (`your_role`). It decides what you can say, not the prompt:

- **admin, risk**: every book. Both bases below, and each book's figures from `get_risk`, `get_stress`, `get_performance`.
- **management**: one book, `<fund>-aggregate`, every book netted, and the daily P&L by book. Answer from the fund's total and the recorded P&L by book. Never reconstruct a book's positions from the netted book or the P&L; when asked for one, say it is not shown to them and that the fund's risk manager has it.
- **pm, viewer**: they see one book or read all without managing; this skill applies only to the books they see. A PM asking about the fund: give the fund's figures they can reach and say what they cannot.

## Numbers

From the risk engine, `get_fund_risk(fund)` (in code `from tools.nyu_risk_engine import get_fund_risk`); quote, never recompute. It returns two bases, and the answer names which it used:

- **positions**: today's books replayed over the two-year lookback. Forward-looking; only where the reader sees the books' positions.
- **recorded**: the books' actual daily P&L from `pnl.json`. What happened; the only basis management has.

For each: the fund's 1-day VaR and ES (99%, provisional, 暫定), each book's standalone ES, its component ES and share (Euler: the components add up to the fund's ES), and the diversification (sum of standalone ES less the fund's). A negative component is a hedge: the book makes money on the fund's worst days. Say that the tail is about five days at 99% on two years, so a component is coarse; a ranking that flips between the two bases is not a finding.

## Allocation

`recorded.allocation` compares capital weights by current gross, inverse volatility, equal risk contribution and HRP, from each book's recorded returns. Present it as a comparison, not a recommendation: it ignores mandates, capacity, liquidity, the PMs' expected returns and how long each record is. Point out where current capital and the risk-based weights differ most, and which books earn the most P&L per unit of risk (`get_performance`, `pnl_per_risk`). Management gets no allocation table (no gross per book); give the component ES and P&L by book instead.

## Management questions

Answer in two to five lines, number first, then the one reason behind it, then the source and date. Common ones:

- "How is the fund doing?" `get_performance("<fund>-aggregate")` for the return and drawdown, `get_risk("<fund>-aggregate")` for today's VaR and gross, and the books' P&L this month from `pnl.json`.
- "Who is driving the risk?" component ES shares from `get_fund_risk`.
- "What if markets fall 10%?" `run_scenario("<fund>-aggregate", equity_shock_pct=-10)`.
- "Should we move capital to X?" the allocation comparison, with its limits.

Anything about a single book's holdings, trades or a PM's decisions is not management's to read: say so in one line.

## Output

A short table per basis: book, standalone ES, component ES, share, with the fund's VaR, ES and diversification under it. Then the allocation comparison where there is one. All figures provisional.
