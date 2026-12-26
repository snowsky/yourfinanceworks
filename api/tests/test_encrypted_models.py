"""Models with encrypted columns: what is stored, and what is read back.

These use the real cipher on an in-memory database. test_encrypted_column_layer
covers the column types themselves.
"""
from unittest.mock import Mock

import pytest
from sqlalchemy import Column, Integer, String, Text, create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

import core.models.database  # noqa: F401  (app import order)
import core.utils.column_encryptor as ce
from core.models.database import clear_tenant_context, set_tenant_context
from core.services.encryption_service import EncryptionService
from core.services.key_management_service import KeyManagementService
from core.utils.column_encryptor import EncryptedColumn, EncryptedJSON

ModelBase = declarative_base()

KEYS = {
    1: "Zmlyc3QtdGVuYW50LXRlc3Qta2V5LW1hdGVyaWFs",
    2: "c2Vjb25kLXRlbmFudC10ZXN0LWtleS1tYXRlcmlhbA==",
}


class Person(ModelBase):
    __tablename__ = "people"

    id = Column(Integer, primary_key=True)
    email = Column(EncryptedColumn(), nullable=False)
    first_name = Column(EncryptedColumn(), nullable=True)
    last_name = Column(EncryptedColumn(), nullable=True)


class Document(ModelBase):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True)
    number = Column(String, nullable=False)
    notes = Column(EncryptedColumn(Text), nullable=True)
    custom_fields = Column(EncryptedJSON(), nullable=True)


@pytest.fixture
def service(monkeypatch):
    keys = Mock(spec=KeyManagementService)
    keys.retrieve_tenant_key.side_effect = lambda tenant_id: KEYS[tenant_id]
    real = EncryptionService(key_management_service=keys)
    monkeypatch.setattr(ce, "get_encryption_service", lambda: real)
    monkeypatch.setenv("ENCRYPTION_ENABLED", "true")
    monkeypatch.setenv("DB_INIT_PHASE", "false")
    return real


@pytest.fixture
def db(service):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    ModelBase.metadata.create_all(engine)
    set_tenant_context(1)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        clear_tenant_context()
        engine.dispose()


def _stored(db, columns, table, row_id):
    return db.execute(
        text(f"SELECT {columns} FROM {table} WHERE id = :id"), {"id": row_id}
    ).one()


def _add(db, row):
    db.add(row)
    db.commit()
    return row.id


def test_text_is_stored_encrypted_and_reads_back(db, service):
    row_id = _add(db, Person(email="test@example.com", first_name="John", last_name="Doe"))

    stored = _stored(db, "email, first_name, last_name", "people", row_id)

    assert [service.decrypt_data(value, 1) for value in stored] == ["test@example.com", "John", "Doe"]
    assert not set(stored) & {"test@example.com", "John", "Doe"}
    person = db.get(Person, row_id)
    assert (person.email, person.first_name, person.last_name) == ("test@example.com", "John", "Doe")


def test_json_is_stored_encrypted_and_reads_back(db, service):
    fields = {"project": "PROJ-123", "metadata": {"priority": "high", "tags": ["urgent"]}}
    row_id = _add(db, Document(number="INV-001", notes="Confidential", custom_fields=fields))

    number, notes, custom_fields = _stored(db, "number, notes, custom_fields", "documents", row_id)

    assert number == "INV-001"
    assert "Confidential" not in notes
    assert "PROJ-123" not in custom_fields
    assert service.decrypt_json(custom_fields, 1) == fields
    assert db.get(Document, row_id).custom_fields == fields


def test_empty_and_missing_values_stay_as_they_are(db):
    row_id = _add(db, Person(email="test@example.com", first_name="", last_name=None))

    assert tuple(_stored(db, "first_name, last_name", "people", row_id)) == ("", None)
    person = db.get(Person, row_id)
    assert person.first_name == ""
    assert person.last_name is None


def test_update_encrypts_the_new_value(db, service):
    row_id = _add(db, Person(email="old@example.com", first_name="Same"))

    db.get(Person, row_id).email = "new@example.com"
    db.commit()

    stored, = _stored(db, "email", "people", row_id)
    assert service.decrypt_data(stored, 1) == "new@example.com"
    assert db.get(Person, row_id).first_name == "Same"


def test_bulk_update_encrypts_the_new_value(db, service):
    ids = [_add(db, Person(email=f"user{i}@example.com", last_name="Before")) for i in range(3)]

    db.query(Person).update({Person.last_name: "After"})
    db.commit()

    for row_id in ids:
        stored, = _stored(db, "last_name", "people", row_id)
        assert stored != "After"
        assert service.decrypt_data(stored, 1) == "After"


def test_each_tenant_is_encrypted_with_its_own_key(db, service):
    first = _add(db, Person(email="test@example.com"))
    set_tenant_context(2)
    second = _add(db, Person(email="test@example.com"))

    first_stored, = _stored(db, "email", "people", first)
    second_stored, = _stored(db, "email", "people", second)

    assert service.decrypt_data(first_stored, 1) == "test@example.com"
    assert service.decrypt_data(second_stored, 2) == "test@example.com"
    # Another tenant's value never comes back readable.
    db.expire_all()
    assert db.get(Person, first).email == first_stored


def test_saving_without_a_tenant_is_refused(db):
    clear_tenant_context()
    db.add(Person(email="test@example.com"))

    with pytest.raises(Exception, match="Tenant context required"):
        db.commit()

    db.rollback()
    assert db.query(Person).count() == 0


def test_rows_saved_before_encryption_still_read(db):
    db.execute(text("INSERT INTO people (id, email, first_name) VALUES (7, 'old@example.com', 'John')"))
    db.commit()

    person = db.get(Person, 7)

    assert (person.email, person.first_name) == ("old@example.com", "John")
