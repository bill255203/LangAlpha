"""NYU risk 0004: the management role, which reads a fund's totals only.

A ``management`` member sees each of the fund's books netted into one
read-only book and the daily P&L by book, never a book's own positions or
trades (``funds.py``). Downgrading removes every management membership.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk 0003``
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE nyu_fund_members DROP CONSTRAINT nyu_fund_members_role_check"
    )
    op.execute(
        "ALTER TABLE nyu_fund_members ALTER COLUMN role TYPE character varying(12)"
    )
    op.execute(
        "ALTER TABLE nyu_fund_members ADD CONSTRAINT nyu_fund_members_role_check"
        " CHECK (role IN ('admin', 'risk', 'pm', 'viewer', 'management'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM nyu_fund_members WHERE role = 'management'")
    op.execute(
        "ALTER TABLE nyu_fund_members DROP CONSTRAINT nyu_fund_members_role_check"
    )
    op.execute(
        "ALTER TABLE nyu_fund_members ALTER COLUMN role TYPE character varying(8)"
    )
    op.execute(
        "ALTER TABLE nyu_fund_members ADD CONSTRAINT nyu_fund_members_role_check"
        " CHECK (role IN ('admin', 'risk', 'pm', 'viewer'))"
    )
