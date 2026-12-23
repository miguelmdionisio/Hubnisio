import uuid

import psycopg
import pytest

from hubnisio.cli import main


def test_bootstrap_creates_owner_once(
    migrated_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    args = ["bootstrap", "--email", email, "--name", "Owner"]

    assert main(args) == 0
    assert main(args) == 1
    assert "already exists" in capsys.readouterr().err

    with psycopg.connect(migrated_database) as connection:
        rows = connection.execute(
            """
            SELECT u.display_name, u.is_admin
            FROM core.users u
            WHERE u.email = %s
            """,
            (email,),
        ).fetchall()
    assert rows == [("Owner", True)]

    with psycopg.connect(migrated_database) as connection:
        groups, categories, rules = connection.execute(
            """
            SELECT count(*) FILTER (WHERE c.parent_id IS NULL),
                   count(*) FILTER (WHERE c.parent_id IS NOT NULL),
                   (SELECT count(*) FROM finance.rules r WHERE r.user_id = u.id)
            FROM core.users u
            JOIN finance.categories c ON c.user_id = u.id
            WHERE u.email = %s
            GROUP BY u.id
            """,
            (email,),
        ).fetchone() or (0, 0, 0)
    assert (groups, categories, rules) == (11, 42, 6)  # a user starts with defaults


def test_renormalize_an_account_without_syncs(
    migrated_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    account_id = uuid.uuid4()

    assert main(["renormalize", "--account", str(account_id)]) == 0
    assert (
        f"Account {account_id}: replayed 0 syncs, 0 transactions, 0 removed."
        in capsys.readouterr().out
    )
