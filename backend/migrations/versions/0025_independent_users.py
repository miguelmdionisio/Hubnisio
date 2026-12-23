"""Users instead of households (M10 U2, ADR-0011).

- Bank data loses `household_id`: it belongs to its account's owners (`account_owners`), and each
  owner's settings for the account (hidden, net worth, shared pot) move to their row there.
- What a user decided (categories, merchants, rules, budgets, annotations, assignments, transfer
  pairs, recurring payments) carries their `user_id`. What's about a transaction is unique per
  transaction and user, so each owner of a joint account has their own.
- Households, memberships and account visibility go. The household owner becomes the hub's
  administrator (`users.is_admin`).
- The `analytics` views are rebuilt on that, without the household view.

It refuses to run when a household has more than one member: it can't tell whose decisions are
whose.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23
"""

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The tables whose household_id goes without a user_id in its place.
BANK_DATA = (
    "accounts",
    "sync_runs",
    "provider_payloads",
    "transactions",
    "balance_snapshots",
    "fills",
    "portfolio_snapshots",
    "holding_snapshots",
)
# The user layer's tables, whose household_id becomes user_id. True: with an index of its own.
USER_LAYER = {
    "categories": False,
    "counterparties": True,
    "counterparty_aliases": False,
    "transaction_annotations": False,
    "rules": True,
    "category_assignments": False,
    "transfers": False,
    "transfer_dismissals": False,
    "budgets": True,
    "recurring_series": True,
}


def _earlier(name: str) -> ModuleType:
    """An earlier migration, for the views that stay as it made them (and, going down, for the
    ones this replaced). Migrations are never edited once released, so that's a frozen copy."""
    path = Path(__file__).with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"migration_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No migration {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_M11 = _earlier("0011_analytics")
_M12 = _earlier("0012_ai_suggestions")
_M13 = _earlier("0013_net_worth_views")
_M14 = _earlier("0014_mask_ibans")
_M17 = _earlier("0017_instrument_prices")

View = tuple[str, str, str]  # name, comment, query


def _same(module: ModuleType, *names: str) -> list[View]:
    return [view for view in module.VIEWS if view[0] in names]


def _masked(column: str) -> str:
    return f"regexp_replace({column}, '{_M14.IBAN}', '{_M14.MASK}', 'gi')"


_RATE = """
    LEFT JOIN LATERAL (
        SELECT r.rate FROM finance.fx_rates r
        WHERE r.quote_currency = t.currency AND r.on <= t.occurred_on AND r.on >= t.occurred_on - 10
        ORDER BY r.on DESC
        LIMIT 1
    ) fx ON true
"""

# The member's pair of a transaction, its other side, and that side's account if it's a pot.
_PAIR = """
    LEFT JOIN finance.transfers tr
        ON tr.user_id = v.user_id AND t.id IN (tr.outgoing_id, tr.incoming_id)
    LEFT JOIN finance.transactions other
        ON other.id IN (tr.outgoing_id, tr.incoming_id) AND other.id <> t.id
    LEFT JOIN analytics.visible_accounts ov ON ov.account_id = other.account_id
"""

# Every finance view, in creation order (each may read the ones before it).
VIEWS: list[View] = [
    (
        "me",
        "The member this login acts for.",
        """
        SELECT u.id AS user_id, u.display_name
        FROM core.ai_logins l
        JOIN core.users u ON u.id = l.user_id
        WHERE l.role_name = session_user::text
        """,
    ),
    (
        "visible_accounts",
        "The accounts the member owns, the only ones whose data they may see. counted: it counts "
        "in their totals (it isn't one of their shared pots). listed: not hidden.",
        """
        SELECT o.account_id, o.user_id, NOT o.is_pot AS counted, o.hidden_at IS NULL AS listed,
               o.is_pot, o.pot_category_id, o.include_in_net_worth
        FROM finance.account_owners o
        JOIN analytics.me ON me.user_id = o.user_id
        """,
    ),
    (
        "accounts",
        "The member's accounts, hidden ones included (their history still counts). A shared pot "
        "(is_pot) is left out of their totals, where money moved into it is spending in "
        "pot_category_id. An investment account (is_investment) is valued from its portfolio, "
        "not a bank balance.",
        """
        SELECT a.id,
               coalesce(
                   nullif(a.display_name, ''),
                   nullif(a.product, ''),
                   concat_ws(' ', a.institution_name, a.currency,
                       CASE a.cash_account_type
                           WHEN 'SVGS' THEN 'savings'
                           WHEN 'CARD' THEN 'card'
                           WHEN 'LOAN' THEN 'loan'
                       END)
               ) AS name,
               a.institution_name AS institution,
               a.currency,
               a.cash_account_type AS account_type,
               v.is_pot,
               v.pot_category_id,
               v.include_in_net_worth,
               NOT v.listed AS hidden,
               a.is_investment
        FROM finance.accounts a
        JOIN analytics.visible_accounts v ON v.account_id = a.id
        """,
    ),
    (
        "transactions",
        "Transactions on the member's accounts, booked and pending, with what the member decided "
        "about them. amount is signed (negative = money out); eur_amount is null without an "
        "exchange rate for its day. kind: transfer, else the override, else the category's kind, "
        "else the sign, so money in with an expense category is a refund or repayment that "
        "lowers that category. counted: its account counts in the member's totals; pot_move: a "
        "move to or from a shared pot, which counts there as spending in the pot's category. "
        f"An IBAN in description, bank_counterparty or note shows as {_M14.MASK}.",
        f"""
        SELECT t.id,
               t.account_id,
               t.status::text AS status,
               t.occurred_on,
               t.booking_date,
               t.value_date,
               t.amount,
               t.currency,
               t.original_amount,
               t.original_currency,
               CASE WHEN t.currency = 'EUR' THEN t.amount ELSE t.amount / fx.rate END
                   AS eur_amount,
               CASE
                   WHEN tr.id IS NOT NULL OR ann.kind_override = 'transfer' THEN 'transfer'
                   WHEN ann.kind_override IS NOT NULL THEN ann.kind_override::text
                   WHEN c.id IS NOT NULL THEN c.kind::text
                   WHEN t.amount > 0 THEN 'income'
                   ELSE 'expense'
               END AS kind,
               v.counted,
               coalesce(ov.is_pot, false) AS pot_move,
               {_masked("t.description")} AS description,
               {_masked("t.counterparty_name")} AS bank_counterparty,
               ann.counterparty_id AS merchant_id,
               cp.name AS merchant,
               c.id AS category_id,
               c.name AS category,
               coalesce(c.parent_id, c.id) AS group_id,
               coalesce(g.name, c.name) AS group_name,
               ca.source::text AS category_source,
               coalesce(ann.tags, '{{}}') AS tags,
               coalesce(ann.rule_tags, '{{}}') AS rule_tags,
               {_masked("ann.note")} AS note,
               ann.recurring_series_id,
               nullif(t.bank_transaction_code ->> 'code', '') AS bank_code,
               ov.account_id AS transfer_account_id
        FROM finance.transactions t
        JOIN analytics.visible_accounts v ON v.account_id = t.account_id
        LEFT JOIN finance.transaction_annotations ann
            ON ann.transaction_id = t.id AND ann.user_id = v.user_id
        LEFT JOIN finance.category_assignments ca
            ON ca.transaction_id = t.id AND ca.user_id = v.user_id
        LEFT JOIN finance.categories c ON c.id = ca.category_id
        LEFT JOIN finance.categories g ON g.id = c.parent_id
        LEFT JOIN finance.counterparties cp ON cp.id = ann.counterparty_id
        {_PAIR}
        {_RATE}
        """,  # noqa: S608 (constants only)
    ),
    (
        "monthly_category_spend",
        "Signed sums in euros per month and category, as the app computes spending, cash flow "
        "and budgets: booked transactions that aren't transfers, on the member's accounts that "
        "aren't shared pots; a move to or from a pot counts in the pot's category. category_id "
        "is null for uncategorized, then kind is the override or the sign; otherwise it's the "
        "category's kind. unconverted: transactions left out for want of an exchange rate.",
        f"""
        WITH counted AS (
            -- A move to or from a pot takes the pot's category and its own sign, whatever was
            -- decided about the transaction.
            SELECT t.amount, t.currency, t.occurred_on,
                   coalesce(CASE WHEN ov.is_pot THEN ov.pot_category_id END, ca.category_id)
                       AS category_id,
                   ca.amount AS assigned, ann.kind_override
            FROM finance.transactions t
            JOIN analytics.visible_accounts v ON v.account_id = t.account_id AND v.counted
            {_PAIR}
            LEFT JOIN finance.transaction_annotations ann
                ON ann.transaction_id = t.id AND ann.user_id = v.user_id
                AND ov.is_pot IS NOT TRUE
            LEFT JOIN finance.category_assignments ca
                ON ca.transaction_id = t.id AND ca.user_id = v.user_id
                AND ov.is_pot IS NOT TRUE
            WHERE t.status = 'booked'
              AND ((tr.id IS NULL AND ann.kind_override IS DISTINCT FROM 'transfer')
                   OR ov.is_pot)
        ),
        converted AS (
            SELECT date_trunc('month', t.occurred_on::timestamp)::date AS month,
                   t.category_id,
                   CASE
                       WHEN c.id IS NOT NULL THEN c.kind::text
                       WHEN t.kind_override IS NOT NULL THEN t.kind_override::text
                       WHEN t.amount > 0 THEN 'income'
                       ELSE 'expense'
                   END AS kind,
                   CASE
                       WHEN t.currency = 'EUR' THEN coalesce(t.assigned, t.amount)
                       ELSE coalesce(t.assigned, t.amount) / fx.rate
                   END AS eur
            FROM counted t
            LEFT JOIN finance.categories c ON c.id = t.category_id
            {_RATE}
        )
        SELECT month, category_id, kind,
               sum(eur) AS eur,
               count(*) AS transactions,
               count(*) FILTER (WHERE eur IS NULL) AS unconverted
        FROM converted
        GROUP BY month, category_id, kind
        """,  # noqa: S608 (constants only)
    ),
    (
        "categories",
        "The member's categories, archived ones too. Two levels: groups (parent_id null) and "
        "the categories in them; group_id is the group, or the category itself if it's one.",
        """
        SELECT c.id, c.name, c.kind::text AS kind, c.parent_id,
               coalesce(c.parent_id, c.id) AS group_id,
               coalesce(p.name, c.name) AS group_name,
               c.position, c.archived_at
        FROM finance.categories c
        JOIN analytics.me ON me.user_id = c.user_id
        LEFT JOIN finance.categories p ON p.id = c.parent_id
        """,
    ),
    (
        "merchants",
        "The member's merchants (counterparties), with how many of their transactions each has.",
        """
        SELECT cp.id, cp.name, cp.default_category_id,
               (SELECT count(*)
                FROM finance.transaction_annotations a
                JOIN finance.transactions t ON t.id = a.transaction_id
                JOIN analytics.visible_accounts v
                    ON v.account_id = t.account_id AND v.user_id = a.user_id
                WHERE a.counterparty_id = cp.id) AS transactions
        FROM finance.counterparties cp
        JOIN analytics.me ON me.user_id = cp.user_id
        """,
    ),
    (
        "budgets",
        "Monthly budgets on an expense category or group; category_id is null for the overall "
        "budget, which counts all spending. The amounts are in budget_limits.",
        """
        SELECT b.id, b.category_id, b.rollover, b.overspend::text AS overspend
        FROM finance.budgets b
        JOIN analytics.me ON me.user_id = b.user_id
        """,
    ),
    *_same(_M11, "budget_limits"),
    (
        "recurring_payments",
        "Recurring payments and income detected on the member's accounts; only confirmed ones "
        "(review) count. Status is computed on read from cadence, next_expected_on and "
        "cancelled_on.",
        """
        SELECT s.id, s.account_id, s.counterparty_id AS merchant_id,
               coalesce(nullif(s.custom_name, ''), s.name) AS name,
               s.cadence::text AS cadence, s.kind::text AS kind,
               s.expected_amount, s.currency, s.amount_varies, s.occurrences,
               s.first_seen_on, s.last_seen_on, s.next_expected_on,
               s.previous_amount, s.amount_changed_on,
               s.review::text AS review, s.cancelled_on
        FROM finance.recurring_series s
        JOIN analytics.visible_accounts v
            ON v.account_id = s.account_id AND v.user_id = s.user_id
        """,
    ),
    *_same(_M11, "balances"),
    *_same(_M13, "daily_movements"),
    (
        "account_connections",
        "The member's own bank connections (consents) each of their accounts comes through. A "
        "bank sends every account on a connection the same history, so an account's data starts "
        "with the earliest transaction of any account on its connection.",
        """
        SELECT DISTINCT p.account_id, p.connection_id
        FROM finance.provider_accounts p
        JOIN finance.connections c ON c.id = p.connection_id
        JOIN analytics.visible_accounts v
            ON v.account_id = p.account_id AND v.user_id = c.user_id
        """,
    ),
    *_same(_M13, "fx_rates"),
    *_same(_M17, "portfolios", "holdings", "fills", "instruments", "instrument_prices"),
]

SUGGEST_CATEGORY = (
    _M12.SUGGEST_CATEGORY.replace(
        "SELECT me.user_id, me.household_id INTO member", "SELECT me.user_id INTO member"
    )
    .replace("it isn''t the household''s", "it isn''t the member''s")
    .replace(
        "WHERE ca.transaction_id = t.id AND ca.source <> 'ai'",
        "WHERE ca.transaction_id = t.id AND ca.user_id = member.user_id AND ca.source <> 'ai'",
    )
    .replace(
        "WHERE ca.transaction_id = ANY(accepted) AND ca.source = 'ai'",
        "WHERE ca.transaction_id = ANY(accepted) AND ca.user_id = member.user_id"
        " AND ca.source = 'ai'",
    )
    .replace("(id, household_id, transaction_id", "(id, user_id, transaction_id")
    .replace("uuidv7(), member.household_id,", "uuidv7(), member.user_id,")
)

EVERY_VIEW = (
    [name for name, _, _ in _M11.VIEWS]
    + [name for name, _, _ in _M13.VIEWS]
    + [name for name, _, _ in _M17.VIEWS]
)


def _create(views: Sequence[View]) -> None:
    for name, comment, query in views:
        op.execute(f"CREATE VIEW analytics.{name} WITH (security_barrier) AS {query}")
        op.execute(f"COMMENT ON VIEW analytics.{name} IS '{comment.replace("'", "''")}'")
        op.execute(f"GRANT SELECT ON analytics.{name} TO hub_ai")


def _create_function(body: str) -> None:
    op.execute(body)
    op.execute(
        f"COMMENT ON FUNCTION {_M12.SIGNATURE} IS 'Suggests a category for transactions, with "
        "source ai: only booked ones the member may see that aren''t transfers and have no "
        "category from the user, a rule or a merchant''s default. Replaces an earlier ai "
        "suggestion. skipped: the rest.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_M12.SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_M12.SIGNATURE} TO hub_ai")


def _drop_views(names: Sequence[str]) -> None:
    op.execute(f"DROP FUNCTION {_M12.SIGNATURE}")
    for name in reversed(names):
        op.execute(f"DROP VIEW analytics.{name}")


def _user_key(table: str, *, index: bool = False) -> None:
    op.create_foreign_key(
        f"fk_{table}_user_id_users",
        table,
        "users",
        ["user_id"],
        ["id"],
        source_schema="finance",
        referent_schema="core",
        ondelete="CASCADE",
    )
    if index:
        op.create_index(f"ix_finance_{table}_user_id", table, ["user_id"], schema="finance")


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT FROM core.households h
                LEFT JOIN core.household_members m ON m.household_id = h.id
                GROUP BY h.id HAVING count(m.user_id) <> 1
            ) THEN
                RAISE EXCEPTION 'A household has no member, or more than one: this migration '
                    'gives each household''s data to its only member, so it can''t go on.';
            END IF;
        END
        $$
        """
    )
    _drop_views(EVERY_VIEW)

    op.add_column(
        "users",
        sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="core",
    )
    op.execute(
        "UPDATE core.users u SET is_admin = true FROM core.household_members m"
        " WHERE m.user_id = u.id AND m.role = 'owner'"
    )

    # Each owner's own settings for an account. An account nobody owned goes to the member who
    # saw it.
    op.execute(
        "INSERT INTO finance.account_owners (account_id, user_id)"
        " SELECT a.id, m.user_id FROM finance.accounts a"
        " JOIN core.household_members m ON m.household_id = a.household_id"
        " WHERE NOT EXISTS (SELECT FROM finance.account_owners o WHERE o.account_id = a.id)"
    )
    op.add_column(
        "account_owners",
        sa.Column(
            "include_in_net_worth", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        schema="finance",
    )
    op.add_column(
        "account_owners",
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        schema="finance",
    )
    op.add_column(
        "account_owners",
        sa.Column("is_pot", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="finance",
    )
    op.add_column(
        "account_owners",
        sa.Column("pot_category_id", sa.Uuid(), nullable=True),
        schema="finance",
    )
    op.create_foreign_key(
        "fk_account_owners_pot_category_id_categories",
        "account_owners",
        "categories",
        ["pot_category_id"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="SET NULL",
    )
    op.execute(
        "UPDATE finance.account_owners o"
        " SET include_in_net_worth = a.include_in_net_worth, hidden_at = a.hidden_at,"
        " is_pot = a.is_pot, pot_category_id = a.pot_category_id"
        " FROM finance.accounts a WHERE a.id = o.account_id"
    )
    op.create_index(
        "ix_finance_account_owners_user_id", "account_owners", ["user_id"], schema="finance"
    )
    for column in ("visibility", "include_in_net_worth", "hidden_at", "is_pot", "pot_category_id"):
        op.drop_column("accounts", column, schema="finance")
    op.execute("DROP TYPE finance.account_visibility")

    # The user layer.
    for table, index in USER_LAYER.items():
        if table != "categories":  # has the column already, for categories of one's own
            op.add_column(table, sa.Column("user_id", sa.Uuid(), nullable=True), schema="finance")
        op.execute(
            f"UPDATE finance.{table} t SET user_id = m.user_id FROM core.household_members m"  # noqa: S608
            " WHERE m.household_id = t.household_id"
        )
        op.alter_column(table, "user_id", nullable=False, schema="finance")
        if table != "categories":
            _user_key(table, index=index)
        # The indexes and keys on the column go with it.
        op.drop_column(table, "household_id", schema="finance")
    op.create_index(
        "ix_categories_user_id_parent_id", "categories", ["user_id", "parent_id"], schema="finance"
    )
    op.create_primary_key(
        "pk_counterparty_aliases",
        "counterparty_aliases",
        ["user_id", "alias_key"],
        schema="finance",
    )
    for table, key in (
        ("transaction_annotations", ["transaction_id", "user_id"]),
        ("transfer_dismissals", ["user_id", "outgoing_id", "incoming_id"]),
    ):
        op.drop_constraint(f"pk_{table}", table, schema="finance", type_="primary")
        op.create_primary_key(f"pk_{table}", table, key, schema="finance")
    for side in ("outgoing_id", "incoming_id"):
        op.drop_constraint(f"uq_transfers_{side}", "transfers", schema="finance", type_="unique")
        op.create_unique_constraint(
            f"uq_transfers_user_id_{side}", "transfers", ["user_id", side], schema="finance"
        )
        op.create_index(f"ix_finance_transfers_{side}", "transfers", [side], schema="finance")
    op.create_index(
        "uq_budgets_user_id_overall",
        "budgets",
        ["user_id"],
        unique=True,
        schema="finance",
        postgresql_where=sa.text("category_id IS NULL"),
    )

    # Bank data, and the connections, which have had their user_id all along.
    for table in ("connections", *BANK_DATA):
        op.drop_column(table, "household_id", schema="finance")
    op.create_index(
        "ix_accounts_identification_hash", "accounts", ["identification_hash"], schema="finance"
    )
    op.create_index("ix_accounts_iban", "accounts", ["iban"], schema="finance")

    op.drop_table("household_members", schema="core")
    op.drop_table("households", schema="core")
    op.execute("DROP TYPE core.household_role")

    _create(VIEWS)
    _create_function(SUGGEST_CATEGORY)


def downgrade() -> None:
    """A household for each user, holding what's theirs. A joint account has no place there."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT FROM finance.account_owners GROUP BY account_id HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION 'An account has two owners: households can''t hold it.';
            END IF;
        END
        $$
        """
    )
    _drop_views([name for name, _, _ in VIEWS])

    role = postgresql.ENUM("owner", "member", name="household_role", schema="core")
    role.create(op.get_bind())
    op.create_table(
        "households",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_households"),
        schema="core",
    )
    op.create_table(
        "household_members",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            postgresql.ENUM(name="household_role", schema="core", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["core.households.id"],
            name="fk_household_members_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["core.users.id"],
            name="fk_household_members_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("household_id", "user_id", name="pk_household_members"),
        schema="core",
    )
    # A household takes its user's id, so the rows below need no lookup.
    op.execute("INSERT INTO core.households (id, name) SELECT id, 'Home' FROM core.users")
    op.execute(
        "INSERT INTO core.household_members (household_id, user_id, role)"
        " SELECT id, id, 'owner' FROM core.users"
    )
    op.drop_column("users", "is_admin", schema="core")

    def household(table: str, source: str, *, index: bool = False) -> None:
        op.add_column(table, sa.Column("household_id", sa.Uuid(), nullable=True), schema="finance")
        op.execute(f"UPDATE finance.{table} t SET household_id = {source}")  # noqa: S608
        op.alter_column(table, "household_id", nullable=False, schema="finance")
        op.create_foreign_key(
            f"fk_{table}_household_id_households",
            table,
            "households",
            ["household_id"],
            ["id"],
            source_schema="finance",
            referent_schema="core",
            ondelete="CASCADE",
        )
        if index:
            op.create_index(
                f"ix_finance_{table}_household_id", table, ["household_id"], schema="finance"
            )

    # An account nobody owns has no user to go to, nor anyone who could see it.
    op.execute(
        "DELETE FROM finance.accounts a WHERE NOT EXISTS"
        " (SELECT FROM finance.account_owners o WHERE o.account_id = a.id)"
    )
    household("connections", "t.user_id")
    household(
        "accounts",
        "(SELECT o.user_id FROM finance.account_owners o WHERE o.account_id = t.id)",
    )
    for table in BANK_DATA[1:]:
        source = "(SELECT a.household_id FROM finance.accounts a WHERE a.id = t.account_id)"
        if table == "provider_payloads":  # one about a connection has no account
            source = (
                "(SELECT c.household_id FROM finance.connections c WHERE c.id = t.connection_id)"
            )
        household(table, source)
    for name in ("ix_accounts_identification_hash", "ix_accounts_iban"):
        op.drop_index(name, "accounts", schema="finance")
    for column in ("identification_hash", "iban"):
        op.create_index(
            f"uq_accounts_household_id_{column}",
            "accounts",
            ["household_id", column],
            unique=True,
            schema="finance",
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )

    op.drop_index("uq_budgets_user_id_overall", "budgets", schema="finance")
    for side in ("outgoing_id", "incoming_id"):
        op.drop_index(f"ix_finance_transfers_{side}", "transfers", schema="finance")
        op.drop_constraint(
            f"uq_transfers_user_id_{side}", "transfers", schema="finance", type_="unique"
        )
        op.create_unique_constraint(f"uq_transfers_{side}", "transfers", [side], schema="finance")
    op.drop_index("ix_categories_user_id_parent_id", "categories", schema="finance")
    for table in ("transaction_annotations", "transfer_dismissals", "counterparty_aliases"):
        op.drop_constraint(f"pk_{table}", table, schema="finance", type_="primary")
    for table, index in USER_LAYER.items():
        household(table, "t.user_id", index=index)
        if table == "categories":
            op.alter_column(table, "user_id", nullable=True, schema="finance")
            op.execute("UPDATE finance.categories SET user_id = NULL")
        else:
            op.drop_column(table, "user_id", schema="finance")
    for table, key in (
        ("transaction_annotations", ["transaction_id"]),
        ("transfer_dismissals", ["outgoing_id", "incoming_id"]),
        ("counterparty_aliases", ["household_id", "alias_key"]),
    ):
        op.create_primary_key(f"pk_{table}", table, key, schema="finance")
    op.create_index(
        "ix_categories_household_id_parent_id",
        "categories",
        ["household_id", "parent_id"],
        schema="finance",
    )
    op.create_index(
        "uq_budgets_household_id_overall",
        "budgets",
        ["household_id"],
        unique=True,
        schema="finance",
        postgresql_where=sa.text("category_id IS NULL"),
    )

    visibility = postgresql.ENUM("shared", "private", name="account_visibility", schema="finance")
    visibility.create(op.get_bind())
    for column in (
        sa.Column(
            "visibility",
            postgresql.ENUM(name="account_visibility", schema="finance", create_type=False),
            server_default="shared",
            nullable=False,
        ),
        sa.Column(
            "include_in_net_worth", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_pot", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("pot_category_id", sa.Uuid(), nullable=True),
    ):
        op.add_column("accounts", column, schema="finance")
    op.create_foreign_key(
        "fk_accounts_pot_category_id_categories",
        "accounts",
        "categories",
        ["pot_category_id"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="SET NULL",
    )
    op.execute(
        "UPDATE finance.accounts a"
        " SET include_in_net_worth = o.include_in_net_worth, hidden_at = o.hidden_at,"
        " is_pot = o.is_pot, pot_category_id = o.pot_category_id"
        " FROM finance.account_owners o WHERE o.account_id = a.id"
    )
    op.drop_index("ix_finance_account_owners_user_id", "account_owners", schema="finance")
    for name in ("include_in_net_worth", "hidden_at", "is_pot", "pot_category_id"):
        op.drop_column("account_owners", name, schema="finance")

    # The views as migrations 0011 to 0017 left them.
    _create(_M11.VIEWS[:2])
    accounts = _M17._ACCOUNTS.format(extra=",\n               a.is_investment")
    transactions = _M14.TRANSACTIONS.format(
        description=_masked("t.description"),
        counterparty=_masked("t.counterparty_name"),
        note=_masked("ann.note"),
    )
    _create(
        [
            ("accounts", _M17._ACCOUNTS_COMMENT_T3, accounts),
            ("transactions", _M14.MASKED_COMMENT, transactions),
        ]
    )
    _create(_M11.VIEWS[4:])
    _create(_M13.VIEWS)
    _create(_M17.VIEWS)
    _create_function(_M12.SUGGEST_CATEGORY)
