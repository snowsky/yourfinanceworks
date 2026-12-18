"""db_init column backfill must tolerate concurrent API replicas."""
import os
import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, inspect, text

import db_init


def test_if_not_exists_only_on_postgres():
    pg = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    lite = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    assert db_init._if_not_exists(pg) == "IF NOT EXISTS "
    assert db_init._if_not_exists(lite) == ""


def test_master_columns_added_on_sqlite(tmp_path):
    url = f"sqlite:///{tmp_path}/m.db"
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE master_users (id INTEGER PRIMARY KEY)"))
        c.execute(text("CREATE TABLE api_clients (id INTEGER PRIMARY KEY)"))
    db_init.ensure_required_columns(url)
    cols = {c["name"] for c in inspect(create_engine(url)).get_columns("master_users")}
    assert {"password_changed_at", "mfa_chain_enabled"} <= cols
    assert "expires_at" in {c["name"] for c in inspect(create_engine(url)).get_columns("api_clients")}


@pytest.mark.skipif(not os.environ.get("DB_INIT_PG_URL"), reason="needs a throwaway Postgres (DB_INIT_PG_URL)")
def test_concurrent_backfill_on_postgres():
    url = os.environ["DB_INIT_PG_URL"]
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS master_users"))
        c.execute(text("CREATE TABLE master_users (id SERIAL PRIMARY KEY)"))
    errors = []
    orig = db_init.logger.error

    def capture(msg, *a, **k):
        errors.append(str(msg))
        orig(msg, *a, **k)

    db_init.logger.error = capture
    try:
        threads = [threading.Thread(target=db_init.ensure_required_columns, args=(url,)) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    finally:
        db_init.logger.error = orig
    assert errors == []
    assert "password_changed_at" in {c["name"] for c in inspect(create_engine(url)).get_columns("master_users")}
