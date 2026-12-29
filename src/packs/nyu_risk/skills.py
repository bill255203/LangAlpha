"""NYU portfolio risk's skills, each placed in the registry the model reads.

Each description is the `description:` of the skill's SKILL.md frontmatter in
src/packs/nyu_risk/plugins/nyu_portfolio_risk/skills/, copied verbatim (locked by
tests/unit/nyu_portfolio_risk/test_plugin.py). The others read risk-dashboard's
conventions and scripts, so they require it.
"""

from __future__ import annotations

from harness.agent.parts import PlacedSkill, SkillDefinition

SKILLS: tuple[PlacedSkill, ...] = (
    PlacedSkill(
        SkillDefinition(
            name="risk-dashboard",
            description=(
                "Portfolio risk dashboard built from the user's saved portfolios: holdings, gross and net exposure, daily P&L, concentration, correlation heatmap, provisional VaR/ES, fixed stress scenarios and Fama-French factor exposure, one selector across every portfolio, refreshed on a schedule. Also refreshes the risk numbers the other portfolio-risk skills read. Triggers on risk dashboard, portfolio dashboard, refresh my risk, update the risk numbers, show my books, VaR dashboard."
            ),
            skill_md_path="skills/risk-dashboard/SKILL.md",
            command="risk-dashboard",
        ),
        after="xlsx",
    ),
    PlacedSkill(
        SkillDefinition(
            name="import-portfolio",
            description=(
                "Import or change the user's portfolios for the risk skills: turn any holdings file they attach (broker CSV or Excel export, PDF statement, screenshot) into positions saved in their profile, import a trade blotter or daily P&L history, load the example portfolios or a simulated four-PM fund with two years of trades and P&L, edit, rename or remove positions and portfolios, or share a fund with others by role. Use when the user attaches a holdings, trades or P&L file, even with no message. Triggers on import portfolio, upload my positions, here are my holdings, here are my trades, P&L history, update my book, load the example portfolios, simulated fund, demo data, add, cut or close a position, remove a portfolio, add a member, share my fund."
            ),
            skill_md_path="skills/import-portfolio/SKILL.md",
            command="import-portfolio",
            requires=("risk-dashboard",),
        ),
        after="risk-dashboard",
    ),
    PlacedSkill(
        SkillDefinition(
            name="sod-eod-review",
            description=(
                "Start-of-day or end-of-day review of the user's portfolios from the risk dashboard's numbers: P&L and exposure changes first, then the news, earnings and macro events behind them, then a few suggestions. Triggers on start of day, end of day, SoD, EoD, morning risk review, close review, what moved my book, daily portfolio summary."
            ),
            skill_md_path="skills/sod-eod-review/SKILL.md",
            command="sod-eod-review",
            requires=("risk-dashboard",),
        ),
        after="import-portfolio",
    ),
    PlacedSkill(
        SkillDefinition(
            name="scenario-regime",
            description=(
                "Scenario and regime analysis of the user's portfolios: the fixed historical and hypothetical stress scenarios, ad-hoc crisis windows the user asks about, correlation shifts in stress, and market regime detection by volatility threshold and hidden Markov model. Triggers on stress test, scenario analysis, what if rates rise, replay 2008, crisis scenario, regime, risk-on risk-off, volatility regime, correlation breakdown."
            ),
            skill_md_path="skills/scenario-regime/SKILL.md",
            command="scenario-regime",
            requires=("risk-dashboard",),
        ),
        after="sod-eod-review",
    ),
    PlacedSkill(
        SkillDefinition(
            name="portfolio-construction",
            description=(
                "Portfolio construction for the user's books: Black-Litterman with their views, hierarchical risk parity, and constrained mean-variance or minimum-risk optimisation with riskfolio-lib or PyPortfolioOpt, compared with the current weights as suggestions. Triggers on optimise my portfolio, rebalance, target weights, Black-Litterman, HRP, risk parity, efficient frontier, minimum variance, what should my weights be."
            ),
            skill_md_path="skills/portfolio-construction/SKILL.md",
            command="portfolio-construction",
            requires=("risk-dashboard",),
        ),
        after="scenario-regime",
    ),
    PlacedSkill(
        SkillDefinition(
            name="performance-attribution",
            description=(
                "Performance and attribution of the user's portfolios: return, Sharpe, Sortino, hit rate, payoff ratio and drawdowns with quantstats, dollar against risk-normalised P&L, and a split of P&L into benchmark beta and residual alpha, by position, strategy and theme. Triggers on performance, attribution, Sharpe ratio, Sortino, drawdown, hit rate, how did my book do, alpha vs beta, which strategy made money."
            ),
            skill_md_path="skills/performance-attribution/SKILL.md",
            command="performance-attribution",
            requires=("risk-dashboard",),
        ),
        after="portfolio-construction",
    ),
    PlacedSkill(
        SkillDefinition(
            name="fund-oversight",
            description=(
                "Fund-level view across PMs for risk managers and management: how much of the fund's tail risk each book carries (component ES), the diversification the books give each other, capital allocation compared by current gross, inverse volatility, equal risk contribution and HRP, and answers to management questions about the fund as a whole. Triggers on fund risk, risk by PM, who carries the risk, risk contribution, marginal risk, diversification benefit, capital allocation, reallocate capital, risk budget, how is the fund doing, management question."
            ),
            skill_md_path="skills/fund-oversight/SKILL.md",
            command="fund-oversight",
            requires=("risk-dashboard",),
        ),
        after="performance-attribution",
    ),
    PlacedSkill(
        SkillDefinition(
            name="risk-manager",
            description=(
                "Risk manager's read of one book or every book: what the risk is today (exposure, beta, VaR/ES, Greeks, stress, factor tilts) from the risk engine, which of the fund's risk limits are at warn or block, and a short list of concrete adjustments with the risk each one removes. Also checks a proposed trade against the limits (ok, warn, block) and reports P&L from the recorded fills. Works alone or as the risk-manager subagent. Triggers on risk check, how risky is my book, what is my VaR, review my portfolio risk, what should I trim, reduce risk, hedge suggestion, is this trade too big, check this trade against my book."
            ),
            skill_md_path="skills/risk-manager/SKILL.md",
            command="risk-manager",
            requires=("risk-dashboard",),
        ),
        after="fund-oversight",
    ),
    PlacedSkill(
        SkillDefinition(
            name="trade-proposal",
            description=(
                "Trade proposal for one stock or ETF: researches the name (price trend, valuation, analyst view, news and upcoming catalysts), decides buy, sell or no trade, and sizes it with a volatility stop from the fund's sizing settings, checked against its risk limits. Returns symbol, side, quantity, entry, stop loss, rationale and what would invalidate it. A proposal only: never places, stages or drafts an order. Works alone or as the trader subagent. Triggers on trade idea, should I buy, should I short, give me a trade on, propose a trade, position size, where should my stop be, trade plan."
            ),
            skill_md_path="skills/trade-proposal/SKILL.md",
            command="trade-proposal",
            requires=("risk-dashboard",),
        ),
        after="risk-manager",
    ),
    PlacedSkill(
        SkillDefinition(
            name="trade-desk",
            description=(
                "Trade desk for one stock or ETF in a book: the trader subagent proposes a sized trade, the risk-manager subagent reviews it against the book's limits (approve, resize or reject), fixed checks follow, then the person approves or rejects the simulated fill in the chat, and only then is it recorded to positions and P&L. Simulated fills only, never a broker order. Triggers on trade desk, run the desk on, propose and review a trade, trade with risk review, put a trade through, simulate a trade in my book."
            ),
            skill_md_path="skills/trade-desk/SKILL.md",
            command="trade-desk",
            requires=("risk-dashboard",),
        ),
        after="trade-proposal",
    ),
)
