"""NYU risk 0006: a person's approval of each simulated fill.

``nyu_fill_approvals`` holds one row a simulated fill a person approved in
the chat (``approve_simulated_fill``): its id (``sim-...``), the book, who
approved it and what (symbol, signed quantity, price). A ``trades.json``
save that adds a fill whose id starts ``sim-`` must match an approval not
used yet, which it then marks used; so an agent can't record a simulated
fill nobody approved.

Downgrading drops every approval.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk 0005``
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE nyu_fill_approvals (
            approval_id character varying(64) PRIMARY KEY CHECK (left(approval_id, 4) = 'sim-'),
            book_id uuid NOT NULL REFERENCES nyu_books (book_id) ON DELETE CASCADE,
            approved_by character varying(255) NOT NULL,
            symbol character varying(50) NOT NULL,
            instrument_type character varying(16) NOT NULL,
            quantity numeric NOT NULL CHECK (quantity <> 0),
            price numeric NOT NULL CHECK (price > 0),
            summary jsonb NOT NULL DEFAULT '{}',
            approved_at timestamptz NOT NULL DEFAULT now(),
            used_at timestamptz
        )
        """
    )
    op.execute("CREATE INDEX nyu_fill_approvals_book ON nyu_fill_approvals (book_id)")


def downgrade() -> None:
    op.execute("DROP TABLE nyu_fill_approvals")
