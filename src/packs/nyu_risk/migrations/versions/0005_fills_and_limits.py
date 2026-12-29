"""NYU risk 0005: fill ids and risk limits.

``nyu_trades.fill_id`` is a fill's own id, unique within its book (empty for a
trade imported without one), so one fill is never counted twice.
``nyu_funds.limits`` and ``nyu_books.limits`` hold the risk limits a fund sets
and a book's own on top (``{"<limit>": {"warn": x, "block": y}}``, shares of
NAV; empty means the provisional defaults), and ``nyu_books.nav`` the book's
NAV. They are shown in ``funds.json``; admins and the risk role set them.

Downgrading drops the fill ids, every limit and every NAV.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk 0004``
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE nyu_trades ADD COLUMN fill_id character varying(64) NOT NULL DEFAULT ''"
    )
    op.execute(
        "CREATE UNIQUE INDEX nyu_trades_fill ON nyu_trades (book_id, fill_id)"
        " WHERE fill_id <> ''"
    )
    op.execute("ALTER TABLE nyu_funds ADD COLUMN limits jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE nyu_books ADD COLUMN limits jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE nyu_books ADD COLUMN nav numeric CHECK (nav > 0)")


def downgrade() -> None:
    op.execute("ALTER TABLE nyu_books DROP COLUMN nav")
    op.execute("ALTER TABLE nyu_books DROP COLUMN limits")
    op.execute("ALTER TABLE nyu_funds DROP COLUMN limits")
    op.execute("DROP INDEX nyu_trades_fill")
    op.execute("ALTER TABLE nyu_trades DROP COLUMN fill_id")
