import re
import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from hubnisio.core import models as core_models
from hubnisio.core.db import MODULE_SCHEMAS, Base
from hubnisio.finance import models as finance_models
from hubnisio.health import models as health_models


def _sync_url(database_url: str) -> str:
    return database_url.replace("postgresql://", "postgresql+psycopg://", 1)


def test_models_match_migrations(migrated_database: str) -> None:
    """Autogenerate finds nothing to do, so the migrations and the models agree."""
    _ = (core_models, finance_models, health_models)
    engine = create_engine(_sync_url(migrated_database))
    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection,
            opts={
                "include_schemas": True,
                "include_name": lambda name, type_, _parents: (
                    type_ != "schema" or name in MODULE_SCHEMAS
                ),
            },
        )
        assert compare_metadata(context, Base.metadata) == []
    engine.dispose()


def test_migrations_downgrade_and_upgrade_cleanly(
    migrated_database: str, alembic_config: Config
) -> None:
    _drop_joint_accounts(migrated_database)
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")

    engine = create_engine(_sync_url(migrated_database))
    with engine.connect() as connection:
        schemas = set(
            connection.execute(
                text("SELECT schema_name FROM information_schema.schemata")
            ).scalars()
        )
    engine.dispose()
    assert {"core", "finance", "health", "procrastinate"} <= schemas


def _drop_joint_accounts(database_url: str) -> None:
    """Other tests' joint accounts, which 0025's downgrade refuses to squeeze into households."""
    engine = create_engine(_sync_url(database_url))
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM finance.accounts WHERE id IN (SELECT account_id"
                " FROM finance.account_owners GROUP BY account_id HAVING count(*) > 1)"
            )
        )
    engine.dispose()


HOUSEHOLD = """
INSERT INTO core.users (id, email, display_name) VALUES (:user, :user || '@example.com', 'Ana');
INSERT INTO core.households (id, name) VALUES (:home, 'Casa');
INSERT INTO core.household_members (household_id, user_id, role) VALUES (:home, :user, 'owner');
INSERT INTO finance.categories (id, household_id, name, kind, position)
    VALUES (:category, :home, 'Rent', 'expense', 0);
INSERT INTO finance.connections
    (id, household_id, user_id, provider, institution_name, institution_country, status)
    VALUES (:connection, :home, :user, 'enable_banking', 'BPI', 'PT', 'active');
INSERT INTO finance.accounts
    (id, household_id, institution_name, currency, is_pot, pot_category_id, include_in_net_worth,
     hidden_at)
    VALUES (:pot, :home, 'BPI', 'EUR', true, :category, false, '2026-10-01'),
           (:unowned, :home, 'BPI', 'EUR', false, NULL, true, NULL);
INSERT INTO finance.account_owners (account_id, user_id) VALUES (:pot, :user);
INSERT INTO finance.provider_payloads (id, household_id, connection_id, kind, request, response)
    VALUES (:payload, :home, :connection, 'transactions', '{}', '{}');
INSERT INTO finance.transactions
    (id, household_id, account_id, status, fingerprint, occurrence_index, amount, currency,
     occurred_on, payload_id)
    VALUES (:spent, :home, :pot, 'booked', :spent, 0, -5, 'EUR', '2026-10-01', :payload);
INSERT INTO finance.transaction_annotations (transaction_id, household_id, note)
    VALUES (:spent, :home, 'kept');
INSERT INTO finance.category_assignments (id, household_id, transaction_id, category_id, source)
    VALUES (:assignment, :home, :spent, :category, 'manual');
"""


def test_a_household_of_one_becomes_a_user_and_back(
    migrated_database: str, alembic_config: Config
) -> None:
    _drop_joint_accounts(migrated_database)
    command.downgrade(alembic_config, "0024")
    names = re.findall(r"(?<!:):([a-z]+)", HOUSEHOLD)
    ids = {name: str(uuid.uuid4()) for name in dict.fromkeys(names)}
    engine = create_engine(_sync_url(migrated_database))
    try:
        with engine.begin() as connection:
            for statement in HOUSEHOLD.split(";\n")[:-1]:
                used = {n: ids[n] for n in re.findall(r"(?<!:):([a-z]+)", statement)}
                casts = re.sub(r"(?<!:):([a-z]+)", r"CAST(:\1 AS uuid)", statement)
                casts = casts.replace("CAST(:user AS uuid) || ", "CAST(:user AS text) || ")
                casts = casts.replace("'booked', CAST(:spent AS uuid)", "'booked', :spent")
                connection.execute(text(casts), used)

        def value(query: str) -> tuple[object, ...]:
            with engine.connect() as connection:
                [row] = connection.execute(
                    text(query),
                    {n: v for n, v in ids.items() if re.search(rf":{n}\b", query)},
                ).fetchall()
            return tuple(str(item) for item in row)

        def second_member() -> None:
            with engine.begin() as connection:
                second = str(uuid.uuid4())
                connection.execute(
                    text(
                        "INSERT INTO core.users (id, email, display_name)"
                        " VALUES (CAST(:id AS uuid), :email, 'Rui')"
                    ),
                    {"id": second, "email": f"{second}@example.com"},
                )
                connection.execute(
                    text(
                        "INSERT INTO core.household_members (household_id, user_id, role) VALUES"
                        " (CAST(:home AS uuid), CAST(:id AS uuid), 'member')"
                    ),
                    {"home": ids["home"], "id": second},
                )

        # Two members: whose decisions are whose can't be told, so nothing changes.
        second_member()
        with pytest.raises(DBAPIError, match="more than one"):
            command.upgrade(alembic_config, "0025")
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM core.household_members WHERE role = 'member'"))
        command.upgrade(alembic_config, "0025")

        user = ids["user"]
        assert value("SELECT is_admin FROM core.users WHERE id = CAST(:user AS uuid)") == ("True",)
        assert value(
            "SELECT user_id, is_pot, pot_category_id, include_in_net_worth, hidden_at IS NULL"
            " FROM finance.account_owners WHERE account_id = CAST(:pot AS uuid)"
        ) == (user, "True", ids["category"], "False", "False")
        assert value(
            "SELECT user_id, is_pot FROM finance.account_owners"
            " WHERE account_id = CAST(:unowned AS uuid)"
        ) == (user, "False")
        kept = (
            "SELECT a.{0}, a.note, c.{0}, ca.{0} FROM finance.transaction_annotations a"
            " JOIN finance.category_assignments ca USING (transaction_id)"
            " JOIN finance.categories c ON c.id = ca.category_id"
            " WHERE a.transaction_id = CAST(:spent AS uuid)"
        )
        assert value(kept.format("user_id")) == (user, "kept", user, user)

        command.downgrade(alembic_config, "0024")
        home = value(
            "SELECT household_id FROM core.household_members WHERE user_id = CAST(:user AS uuid)"
        )[0]
        assert value(kept.format("household_id")) == (home, "kept", home, home)
        assert value(
            "SELECT is_pot, pot_category_id, include_in_net_worth, hidden_at IS NULL, household_id"
            " FROM finance.accounts WHERE id = CAST(:pot AS uuid)"
        ) == ("True", ids["category"], "False", "False", home)
    finally:
        engine.dispose()
        command.upgrade(alembic_config, "head")
