"""Tenant key and master key safety: keys are never silently replaced."""
import base64
import os
import secrets

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.exceptions.encryption_exceptions import EncryptionError
from core.models.models import Tenant, TenantKey
import core.services.key_management_service as kms_mod
from core.services.key_management_service import KeyManagementService


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Tenant.__table__.create(engine)
    TenantKey.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(kms_mod, "get_db_session", factory)
    yield factory
    engine.dispose()


@pytest.fixture
def master_key(monkeypatch, tmp_path):
    key = secrets.token_bytes(32)
    monkeypatch.setenv("MASTER_KEY", base64.b64encode(key).decode())
    monkeypatch.setenv("MASTER_KEY_PATH", str(tmp_path / "master.key"))
    monkeypatch.setenv("KEY_VAULT_PROVIDER", "local")
    return key


def _kms(monkeypatch):
    svc = KeyManagementService()
    monkeypatch.setattr(svc, "audit_key_access", lambda *a, **k: None)
    return svc


def _row(factory, tenant_id):
    s = factory()
    try:
        return s.query(TenantKey).filter_by(tenant_id=tenant_id).one()
    finally:
        s.close()


def test_generate_creates_key_once(db, master_key, monkeypatch):
    svc = _kms(monkeypatch)
    svc.generate_tenant_key(7)
    first = _row(db, 7)
    assert first.version == 1

    key_before = svc._retrieve_local_tenant_key(7)
    svc.generate_tenant_key(7)  # second call must not overwrite
    after = _row(db, 7)
    assert after.encrypted_key_material == first.encrypted_key_material
    assert after.version == 1
    assert svc._retrieve_local_tenant_key(7) == key_before


def test_second_process_adopts_existing_key(db, master_key, monkeypatch):
    a = _kms(monkeypatch)
    b = _kms(monkeypatch)
    a.generate_tenant_key(3)
    key_a = a._key_cache[3]

    b.generate_tenant_key(3)  # e.g. a worker that raced on a cache miss
    assert b._key_cache[3] == key_a
    assert _row(db, 3).version == 1


def test_insert_race_converges_on_winner(db, master_key, monkeypatch):
    winner = _kms(monkeypatch)
    loser = _kms(monkeypatch)
    winner_material = {}

    # The winner's row lands between the loser's existence check and its insert.
    def insert_winner(session, flush_context, instances):
        if any(isinstance(o, TenantKey) for o in session.new) and not winner_material:
            raw = secrets.token_bytes(32)
            material = winner._encrypt_with_master_key(raw)
            winner_material["raw"] = raw
            other = db()
            other.add(TenantKey(tenant_id=5, key_id="tenant_5_v1",
                                encrypted_key_material=material, version=1, is_active=True))
            other.commit()
            other.close()

    event.listen(Session, "before_flush", insert_winner)
    try:
        loser.generate_tenant_key(5)
    finally:
        event.remove(Session, "before_flush", insert_winner)

    expected = base64.b64encode(winner_material["raw"]).decode("ascii")
    assert loser._key_cache[5] == expected
    assert _row(db, 5).version == 1


def test_inactive_key_is_never_replaced(db, master_key, monkeypatch):
    svc = _kms(monkeypatch)
    svc.generate_tenant_key(9)
    s = db()
    s.query(TenantKey).filter_by(tenant_id=9).update({"is_active": False})
    s.commit()
    s.close()
    material = _row(db, 9).encrypted_key_material

    svc._key_cache.clear()
    with pytest.raises(EncryptionError):
        svc.generate_tenant_key(9)
    with pytest.raises(Exception):
        svc._retrieve_local_tenant_key(9)
    assert _row(db, 9).encrypted_key_material == material
    assert svc.has_tenant_key(9) is True
    assert 9 not in svc.list_tenant_keys()


@pytest.mark.parametrize("bad", ["not base64!!", base64.b64encode(b"short").decode()])
def test_bad_master_key_env_fails_closed(db, master_key, monkeypatch, bad):
    monkeypatch.setenv("MASTER_KEY", bad)
    svc = KeyManagementService()  # init logs and leaves the key unset
    assert svc._master_key is None
    with pytest.raises(EncryptionError):
        svc._initialize_master_key()
    assert not os.path.exists(os.environ["MASTER_KEY_PATH"])


def test_missing_master_key_with_existing_tenant_keys_refuses(db, master_key, monkeypatch):
    _kms(monkeypatch).generate_tenant_key(1)
    monkeypatch.delenv("MASTER_KEY")
    svc = KeyManagementService()
    with pytest.raises(EncryptionError):
        svc._initialize_master_key()
    assert not os.path.exists(os.environ["MASTER_KEY_PATH"])


def test_fresh_install_generates_master_key_file(db, master_key, monkeypatch):
    monkeypatch.delenv("MASTER_KEY")
    path = os.environ["MASTER_KEY_PATH"]
    svc = KeyManagementService()
    assert svc._master_key is not None and len(svc._master_key) == 32
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    again = KeyManagementService()
    assert again._master_key == svc._master_key


def test_external_key_vault_is_refused(db, master_key, monkeypatch):
    monkeypatch.setenv("KEY_VAULT_PROVIDER", "aws_kms")
    monkeypatch.setenv("AWS_KMS_MASTER_KEY_ID", "alias/test")
    with pytest.raises(EncryptionError, match="not supported"):
        KeyManagementService()


def test_key_rotation_is_refused_and_key_untouched(db, master_key, monkeypatch):
    import asyncio
    from core.services.encryption_service import AsyncEncryptionService, EncryptionService
    from core.services.key_rotation_service import KeyRotationService

    svc = _kms(monkeypatch)
    svc.generate_tenant_key(4)
    material = _row(db, 4).encrypted_key_material

    with pytest.raises(EncryptionError, match="not supported"):
        svc.rotate_key(4)
    with pytest.raises(EncryptionError, match="not supported"):
        svc.rotate_tenant_key_external(4)
    enc = EncryptionService.__new__(EncryptionService)
    with pytest.raises(EncryptionError, match="not supported"):
        enc.rotate_tenant_key(4)
    async_enc = AsyncEncryptionService.__new__(AsyncEncryptionService)
    with pytest.raises(EncryptionError, match="not supported"):
        asyncio.run(async_enc.rotate_tenant_key_async(4))
    rot = KeyRotationService.__new__(KeyRotationService)
    with pytest.raises(EncryptionError, match="not supported"):
        asyncio.run(rot.rotate_tenant_key(4))

    row = _row(db, 4)
    assert row.encrypted_key_material == material
    assert row.version == 1 and row.is_active
