"""The dashboard's portfolio widget: the portfolios a person may see, and one
of them priced and checked against its limits. Reads only."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.packs.nyu_risk import funds, portfolio_view
from src.server.pack_api.db import get_db_connection
from src.server.pack_api.http import CurrentUserId

router = APIRouter(prefix="/api/v1/nyu-risk/portfolios", tags=["NYU portfolio risk"])


class Portfolio(BaseModel):
    name: str
    #: The fund's name; null for a portfolio in the reader's personal fund.
    fund: str | None
    pm: str
    #: A fund's total, every book netted: what the management role sees.
    aggregate: bool


class PortfolioList(BaseModel):
    portfolios: list[Portfolio]


class Holding(BaseModel):
    key: str
    instrument_type: str
    quantity: float
    #: In USD; null when no price was found.
    price: float | None
    price_source: str | None
    market_value: float | None
    exposure: float | None
    unrealized: float | None
    #: Why ``unrealized`` is null. A fund's total never has one a holding.
    unrealized_missing: (
        Literal["no_price", "no_cost", "trades_differ", "not_comparable", "cash"] | None
    )


class LimitRow(BaseModel):
    limit: str
    #: Shares of NAV.
    value: float | None
    warn: float
    block: float
    status: Literal["ok", "warn", "block", "unknown"]
    #: The name or theme the figure is about.
    on: str | None


class Limits(BaseModel):
    status: Literal["ok", "warn", "block", "incomplete", "no_nav", "no_prices"]
    nav: float | None
    #: No NAV: gross exposure stood in for it, so the rows are a rough guide.
    estimated: bool
    #: Holdings the figures miss, in whole or in part.
    left_out: list[str]
    rows: list[LimitRow]


class PortfolioDetail(BaseModel):
    portfolio: Portfolio
    prices_as_of: str | None
    computed_at: str
    #: The sum over the priced holdings; null when none is.
    market_value: float | None
    n_holdings: int
    n_priced: int
    #: The sum over ``n_unrealized`` of ``n_unrealized_of``; null when none.
    unrealized: float | None
    n_unrealized: int
    n_unrealized_of: int
    has_trades: bool
    expired: list[str]
    holdings: list[Holding]
    limits: Limits


def _portfolio(book: funds.Book) -> Portfolio:
    return Portfolio(
        name=book.name,
        fund=None if book.fund.personal else book.fund.name,
        pm=book.pm,
        aggregate=bool(book.nets),
    )


@router.get("", response_model=PortfolioList)
async def list_portfolios(user_id: CurrentUserId) -> PortfolioList:
    async with get_db_connection() as conn:
        books = await portfolio_view.list_books(conn, user_id)
    return PortfolioList(portfolios=[_portfolio(b) for b in books])


@router.get("/{name}", response_model=PortfolioDetail)
async def get_portfolio(name: str, user_id: CurrentUserId) -> PortfolioDetail:
    # The connection goes back before the pricing, which takes seconds.
    try:
        async with get_db_connection() as conn:
            data = await portfolio_view.fetch_book(conn, user_id, name)
    except portfolio_view.NoSuchPortfolio:
        # The same answer for one that exists and is not theirs to see.
        raise HTTPException(status_code=404, detail="No such portfolio") from None
    valued = await portfolio_view.value_book(data)
    view = portfolio_view.build_view(data, valued)
    return PortfolioDetail(portfolio=_portfolio(data.book), **view)
