"""NYU risk 0002: the fund hierarchy, trades and daily P&L.

``nyu_books`` places each portfolio in the hierarchy (fund, then PM; the
positions' strategy tags are the level below) and is written with
``positions.json``. ``nyu_trades`` and ``nyu_pnl_daily`` are shown to the
agent as ``trades.json`` and ``pnl.json``; a save of either rewrites the
user's rows in one transaction.

Downgrading deletes every user's hierarchy, trades and P&L; back them up first.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk 0001``
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE nyu_books (
            user_id character varying(255) NOT NULL
                REFERENCES users (user_id) ON DELETE CASCADE,
            portfolio character varying(64) NOT NULL,
            fund character varying(64) NOT NULL DEFAULT '',
            pm character varying(100) NOT NULL DEFAULT '',
            benchmark character varying(20) NOT NULL DEFAULT '',
            description text NOT NULL DEFAULT '',
            PRIMARY KEY (user_id, portfolio)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE nyu_trades (
            trade_id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
            user_id character varying(255) NOT NULL
                REFERENCES users (user_id) ON DELETE CASCADE,
            trade_order integer NOT NULL,
            portfolio character varying(64) NOT NULL,
            trade_date date NOT NULL,
            symbol character varying(50) NOT NULL,
            instrument_type character varying(16) NOT NULL,
            quantity numeric NOT NULL,
            price numeric NOT NULL,
            strike numeric,
            expiry date,
            option_right character(1),
            underlying character varying(50),
            multiplier numeric NOT NULL DEFAULT 1,
            fees numeric NOT NULL DEFAULT 0,
            strategy character varying(100) NOT NULL DEFAULT '',
            notes text NOT NULL DEFAULT ''
        )
        """
    )
    op.execute("CREATE INDEX nyu_trades_owner ON nyu_trades (user_id, trade_order)")
    op.execute(
        """
        CREATE TABLE nyu_pnl_daily (
            user_id character varying(255) NOT NULL
                REFERENCES users (user_id) ON DELETE CASCADE,
            portfolio character varying(64) NOT NULL,
            pnl_date date NOT NULL,
            strategy character varying(100) NOT NULL,
            column_order smallint NOT NULL,
            pnl numeric,
            gross_exposure numeric,
            PRIMARY KEY (user_id, portfolio, pnl_date, strategy)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE nyu_pnl_daily")
    op.execute("DROP TABLE nyu_trades")
    op.execute("DROP TABLE nyu_books")
