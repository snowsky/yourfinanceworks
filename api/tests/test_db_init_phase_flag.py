"""init_db() must never leave DB_INIT_PHASE stuck at "true".

While the flag is "true", EncryptedColumn skips decryption on the main thread
and returns raw ciphertext, so a failed startup init (e.g. Postgres still
recovering) must not leave it set for the lifetime of the process.
"""
import os

import pytest

import db_init


@pytest.fixture(autouse=True)
def _restore_flag():
    original = os.environ.get("DB_INIT_PHASE")
    yield
    if original is None:
        os.environ.pop("DB_INIT_PHASE", None)
    else:
        os.environ["DB_INIT_PHASE"] = original


def test_flag_cleared_when_database_unavailable(monkeypatch):
    monkeypatch.setattr(db_init, "wait_for_database", lambda *a, **k: False)

    with pytest.raises(Exception, match="Database connection failed"):
        db_init.init_db()

    assert os.environ.get("DB_INIT_PHASE") == "false"


def test_flag_cleared_when_init_step_raises(monkeypatch):
    monkeypatch.setattr(db_init, "wait_for_database", lambda *a, **k: True)

    def boom(*a, **k):
        assert os.environ.get("DB_INIT_PHASE") == "true"
        raise RuntimeError("schema step failed")

    monkeypatch.setattr(db_init, "ensure_required_columns", boom)

    with pytest.raises(RuntimeError, match="schema step failed"):
        db_init.init_db()

    assert os.environ.get("DB_INIT_PHASE") == "false"
