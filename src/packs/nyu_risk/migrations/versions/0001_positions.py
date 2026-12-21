"""NYU risk 0001: each user's portfolio positions.

One row per position, every portfolio of a user in one table, shown to the
agent as ``.agents/user/profile/positions.json``. A save rewrites the user's
rows in one transaction, so ``position_order`` keeps the order the file has.

Downgrading deletes every user's positions; back the table up first.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk base``
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE nyu_positions (
            position_id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
            user_id character varying(255) NOT NULL
                REFERENCES users (user_id) ON DELETE CASCADE,
            portfolio character varying(64) NOT NULL,
            position_order integer NOT NULL,
            symbol character varying(50) NOT NULL,
            instrument_type character varying(16) NOT NULL,
            quantity numeric NOT NULL,
            strike numeric,
            expiry date,
            option_right character(1),
            underlying character varying(50),
            multiplier numeric NOT NULL DEFAULT 1,
            strategy character varying(100) NOT NULL DEFAULT '',
            theme character varying(100) NOT NULL DEFAULT '',
            proxy character varying(50),
            mark_price numeric,
            currency character(3) NOT NULL DEFAULT 'USD',
            duration numeric,
            notes text NOT NULL DEFAULT '',
            updated_at timestamp with time zone NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX nyu_positions_owner ON nyu_positions (user_id, position_order)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE nyu_positions")
