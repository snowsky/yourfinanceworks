"""EncryptedColumn / EncryptedJSON: always encrypt, never lose data on read."""
import base64
import json
import os

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import core.models.database  # noqa: F401  (app import order)
import core.utils.column_encryptor as ce
from core.utils.column_encryptor import EncryptedColumn, EncryptedJSON, is_ciphertext_shaped


class FakeEncryptionService:
    """Same wire format as EncryptionService: base64(nonce + ciphertext + tag)."""

    def __init__(self):
        self.keys = {1: os.urandom(32), 2: os.urandom(32)}

    def encrypt_data(self, data, tenant_id):
        nonce = os.urandom(12)
        ct = AESGCM(self.keys[tenant_id]).encrypt(nonce, data.encode(), None)
        return base64.b64encode(nonce + ct).decode("ascii")

    def decrypt_data(self, data, tenant_id):
        raw = base64.b64decode(data + "=" * (-len(data) % 4))
        return AESGCM(self.keys[tenant_id]).decrypt(raw[:12], raw[12:], None).decode()

    def encrypt_json(self, value, tenant_id):
        return self.encrypt_data(json.dumps(value), tenant_id)

    def decrypt_json(self, data, tenant_id):
        return json.loads(self.decrypt_data(data, tenant_id))


@pytest.fixture
def svc(monkeypatch, tmp_path):
    monkeypatch.setenv("MASTER_KEY_PATH", str(tmp_path / "master.key"))
    fake = FakeEncryptionService()
    tenant = {"id": 1}
    monkeypatch.setattr(ce, "get_encryption_service", lambda: fake)
    monkeypatch.setattr(ce, "get_tenant_context", lambda: tenant["id"])
    monkeypatch.setenv("ENCRYPTION_ENABLED", "true")
    monkeypatch.setenv("DB_INIT_PHASE", "false")
    fake.tenant = tenant
    return fake


# Plaintext that the old "looks encrypted" guess stored unencrypted.
BASE64_LIKE_PLAINTEXT = [
    "MT84MALT011000012345MTLCAST001S",           # 31-char IBAN
    "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6",          # 32-char API key
    "FAKEkey0123456789abcdefFAKEkey012345678",   # 39-char key-like string
    "Zm9vYmFyYmF6cXV4cXV1eGNvcmdlZ3JhdWx0Z2FycGx5d2FsZG8=",  # base64 of text, 52 chars
]


@pytest.mark.parametrize("plain", BASE64_LIKE_PLAINTEXT)
def test_base64_like_plaintext_is_encrypted_and_reads_back(svc, plain):
    col = EncryptedColumn()
    stored = col.process_bind_param(plain, None)
    assert stored != plain
    assert svc.decrypt_data(stored, 1) == plain
    assert col.process_result_value(stored, None) == plain


def test_own_ciphertext_is_not_double_encrypted(svc):
    col = EncryptedColumn()
    once = svc.encrypt_data("hello", 1)
    assert col.process_bind_param(once, None) == once


def test_other_tenants_ciphertext_is_encrypted_again(svc):
    col = EncryptedColumn()
    foreign = svc.encrypt_data("hello", 2)
    stored = col.process_bind_param(foreign, None)
    assert stored != foreign
    assert svc.decrypt_data(stored, 1) == foreign  # nothing lost


@pytest.mark.parametrize("plain", BASE64_LIKE_PLAINTEXT + ["Acme Ltd", "a@b.com"])
def test_legacy_plaintext_reads_as_is(svc, plain):
    assert EncryptedColumn().process_result_value(plain, None) == plain


def test_undecryptable_ciphertext_is_kept_not_none(svc):
    foreign = svc.encrypt_data("secret", 2)
    assert EncryptedColumn().process_result_value(foreign, None) == foreign


def test_shape_check():
    assert not is_ciphertext_shaped("short")
    assert not is_ciphertext_shaped("MT84MALT011000012345MTLCAST001S")
    real = base64.b64encode(os.urandom(29)).decode()
    assert is_ciphertext_shaped(real)
    assert is_ciphertext_shaped(real.rstrip("="))  # tolerate missing padding


def test_json_roundtrip_and_own_ciphertext(svc):
    col = EncryptedJSON()
    stored = col.process_bind_param({"a": 1}, None)
    assert col.process_result_value(stored, None) == {"a": 1}
    assert col.process_bind_param(stored, None) == stored


def test_json_legacy_plaintext_and_failure(svc):
    col = EncryptedJSON()
    assert col.process_result_value('{"a": 1}', None) == {"a": 1}
    foreign = svc.encrypt_json({"a": 1}, 2)
    assert col.process_result_value(foreign, None) is None


class _Dialect:
    pass


def test_tagged_database_uses_its_own_tenant_key(svc):
    # Request context is tenant 1, but the session points at tenant 2's database.
    tenant2_db = _Dialect()
    setattr(tenant2_db, ce.TENANT_DIALECT_ATTR, 2)
    col = EncryptedColumn()
    stored = col.process_bind_param("jane@example.com", tenant2_db)
    assert svc.decrypt_data(stored, 2) == "jane@example.com"
    assert col.process_result_value(stored, tenant2_db) == "jane@example.com"

    js = EncryptedJSON()
    stored_json = js.process_bind_param({"k": "v"}, tenant2_db)
    assert svc.decrypt_json(stored_json, 2) == {"k": "v"}
    assert js.process_result_value(stored_json, tenant2_db) == {"k": "v"}


def test_untagged_engine_falls_back_to_request_context(svc):
    stored = EncryptedColumn().process_bind_param("x" * 5, _Dialect())
    assert svc.decrypt_data(stored, 1) == "xxxxx"


def test_tenant_engines_are_tagged(monkeypatch, tmp_path):
    from core.services.tenant_database_manager import TenantDatabaseManager

    mgr = TenantDatabaseManager.__new__(TenantDatabaseManager)
    mgr.tenant_engines, mgr.tenant_sessions = {}, {}
    import threading
    mgr._engine_lock = threading.Lock()
    monkeypatch.setattr(mgr, "tenant_database_exists", lambda tid: True, raising=False)
    monkeypatch.setattr(mgr, "get_tenant_database_url",
                        lambda tid: f"sqlite:///{tmp_path}/t{tid}.db", raising=False)
    engine = mgr.get_tenant_engine(42)
    assert getattr(engine.dialect, ce.TENANT_DIALECT_ATTR) == 42
    engine.dispose()
