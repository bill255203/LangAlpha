"""NYU risk 0003: books belong to funds that many people share.

Until now every row was one user's. Now a fund (``nyu_funds``) holds books
(``nyu_books``), and the books hold the positions, trades and daily P&L;
people reach a fund through ``nyu_fund_members`` with a role:

- ``admin``: reads and writes every book, manages the members;
- ``risk``: reads and writes every book;
- ``pm``: reads and writes the books they manage (``nyu_books.pm_user_id``);
- ``viewer``: reads every book.

Each person also has a personal fund (``personal_of``) for books no one else
sees. The upgrade moves every user's rows: a book whose ``fund`` was set goes
to a fund of that name with the user as its admin (the name gets a suffix when
two users used it), the rest to the user's personal fund.

Downgrade gives each book back to its fund's creator, under its own name;
books two funds of one creator share a name with fold into one. Back up first.
Rollback: ``python -m src.packs.migrate downgrade nyu_risk 0002``
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

requires_base = "182"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE nyu_funds (
            fund_id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
            slug character varying(64) NOT NULL UNIQUE,
            name character varying(200) NOT NULL DEFAULT '',
            personal_of character varying(255) UNIQUE
                REFERENCES users (user_id) ON DELETE CASCADE,
            created_by character varying(255)
                REFERENCES users (user_id) ON DELETE SET NULL,
            created_at timestamp with time zone NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE nyu_fund_members (
            fund_id uuid NOT NULL REFERENCES nyu_funds (fund_id) ON DELETE CASCADE,
            user_id character varying(255) NOT NULL
                REFERENCES users (user_id) ON DELETE CASCADE,
            role character varying(8) NOT NULL
                CHECK (role IN ('admin', 'risk', 'pm', 'viewer')),
            added_at timestamp with time zone NOT NULL DEFAULT now(),
            PRIMARY KEY (fund_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX nyu_fund_members_user ON nyu_fund_members (user_id)")
    op.execute(
        """
        CREATE TABLE nyu_fund_books (
            book_id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
            fund_id uuid NOT NULL REFERENCES nyu_funds (fund_id) ON DELETE CASCADE,
            portfolio character varying(64) NOT NULL,
            pm_user_id character varying(255)
                REFERENCES users (user_id) ON DELETE SET NULL,
            pm character varying(100) NOT NULL DEFAULT '',
            benchmark character varying(20) NOT NULL DEFAULT '',
            description text NOT NULL DEFAULT '',
            updated_by character varying(255)
                REFERENCES users (user_id) ON DELETE SET NULL,
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            UNIQUE (fund_id, portfolio)
        )
        """
    )

    # ---- move every user's rows
    op.execute(
        """
        CREATE TEMP TABLE nyu_old_books ON COMMIT DROP AS
        SELECT u.user_id, u.portfolio, COALESCE(b.fund, '') AS fund,
               COALESCE(b.pm, '') AS pm, COALESCE(b.benchmark, '') AS benchmark,
               COALESCE(b.description, '') AS description
        FROM (
            SELECT user_id, portfolio FROM nyu_positions
            UNION SELECT user_id, portfolio FROM nyu_trades
            UNION SELECT user_id, portfolio FROM nyu_pnl_daily
            UNION SELECT user_id, portfolio FROM nyu_books
        ) u
        LEFT JOIN nyu_books b USING (user_id, portfolio)
        """
    )
    op.execute(
        """
        INSERT INTO nyu_funds (slug, name, personal_of, created_by)
        SELECT 'personal-' || substr(md5(user_id), 1, 10), 'Personal', user_id, user_id
        FROM (SELECT DISTINCT user_id FROM nyu_old_books) u
        """
    )
    op.execute(
        """
        INSERT INTO nyu_funds (slug, name, created_by)
        SELECT CASE WHEN count(*) OVER (PARTITION BY fund) = 1 THEN fund
                    ELSE left(fund, 53) || '-' || substr(md5(user_id), 1, 10) END,
               fund, user_id
        FROM (SELECT DISTINCT user_id, fund FROM nyu_old_books WHERE fund <> '') f
        """
    )
    op.execute(
        """
        INSERT INTO nyu_fund_members (fund_id, user_id, role)
        SELECT fund_id, created_by, 'admin' FROM nyu_funds
        """
    )
    op.execute(
        """
        INSERT INTO nyu_fund_books (fund_id, portfolio, pm, benchmark, description, updated_by)
        SELECT f.fund_id, o.portfolio, o.pm, o.benchmark, o.description, o.user_id
        FROM nyu_old_books o
        JOIN nyu_funds f ON f.created_by = o.user_id
         AND ((o.fund = '' AND f.personal_of = o.user_id)
              OR (o.fund <> '' AND f.personal_of IS NULL AND f.name = o.fund))
        """
    )
    for table in ("nyu_positions", "nyu_trades", "nyu_pnl_daily"):
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN book_id uuid"
            " REFERENCES nyu_fund_books (book_id) ON DELETE CASCADE"
        )
        op.execute(
            f"""
            UPDATE {table} t SET book_id = b.book_id
            FROM nyu_fund_books b JOIN nyu_funds f USING (fund_id)
            WHERE f.created_by = t.user_id AND b.portfolio = t.portfolio
            """
        )
    op.execute("ALTER TABLE nyu_pnl_daily DROP CONSTRAINT nyu_pnl_daily_pkey")
    for table in ("nyu_positions", "nyu_trades", "nyu_pnl_daily"):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN book_id SET NOT NULL")
        op.execute(f"ALTER TABLE {table} DROP COLUMN user_id, DROP COLUMN portfolio")
    op.execute(
        "ALTER TABLE nyu_pnl_daily ADD PRIMARY KEY (book_id, pnl_date, strategy)"
    )
    op.execute(
        "CREATE INDEX nyu_positions_book ON nyu_positions (book_id, position_order)"
    )
    op.execute("CREATE INDEX nyu_trades_book ON nyu_trades (book_id, trade_order)")
    op.execute("DROP TABLE nyu_books")
    op.execute("ALTER TABLE nyu_fund_books RENAME TO nyu_books")


def downgrade() -> None:
    op.execute("ALTER TABLE nyu_books RENAME TO nyu_fund_books")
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
        INSERT INTO nyu_books (user_id, portfolio, fund, pm, benchmark, description)
        SELECT DISTINCT ON (f.created_by, b.portfolio)
               f.created_by, b.portfolio,
               CASE WHEN f.personal_of IS NULL THEN f.slug ELSE '' END,
               b.pm, b.benchmark, b.description
        FROM nyu_fund_books b JOIN nyu_funds f USING (fund_id)
        WHERE f.created_by IS NOT NULL
        ORDER BY f.created_by, b.portfolio, f.personal_of NULLS LAST
        """
    )
    op.execute("ALTER TABLE nyu_pnl_daily DROP CONSTRAINT nyu_pnl_daily_pkey")
    for table in ("nyu_positions", "nyu_trades", "nyu_pnl_daily"):
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN user_id character varying(255)"
            " REFERENCES users (user_id) ON DELETE CASCADE,"
            " ADD COLUMN portfolio character varying(64)"
        )
        op.execute(
            f"""
            UPDATE {table} t SET user_id = f.created_by, portfolio = b.portfolio
            FROM nyu_fund_books b JOIN nyu_funds f USING (fund_id)
            WHERE b.book_id = t.book_id
            """
        )
        op.execute(f"DELETE FROM {table} WHERE user_id IS NULL")
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN user_id SET NOT NULL,"
            " ALTER COLUMN portfolio SET NOT NULL, DROP COLUMN book_id"
        )
    op.execute(
        """
        DELETE FROM nyu_pnl_daily a USING nyu_pnl_daily b
        WHERE a.ctid < b.ctid AND a.user_id = b.user_id AND a.portfolio = b.portfolio
          AND a.pnl_date = b.pnl_date AND a.strategy = b.strategy
        """
    )
    op.execute(
        "ALTER TABLE nyu_pnl_daily ADD PRIMARY KEY (user_id, portfolio, pnl_date, strategy)"
    )
    op.execute(
        "CREATE INDEX nyu_positions_owner ON nyu_positions (user_id, position_order)"
    )
    op.execute("CREATE INDEX nyu_trades_owner ON nyu_trades (user_id, trade_order)")
    op.execute("DROP TABLE nyu_fund_books")
    op.execute("DROP TABLE nyu_fund_members")
    op.execute("DROP TABLE nyu_funds")
