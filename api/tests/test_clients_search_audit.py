import pytest
from types import SimpleNamespace

from core.models.models_per_tenant import Client
from core.routers.clients import read_clients


@pytest.mark.asyncio
async def test_search_matches_encrypted_fields_before_pagination(db_session):
    db_session.add_all([
        Client(name="Alpha", email="alpha@example.com"),
        Client(name="Beta", email="target@example.com"),
        Client(name="Gamma", email="gamma@example.com"),
    ])
    db_session.commit()
    result = await read_clients(skip=0, limit=1, search="TARGET", db=db_session, current_user=SimpleNamespace())
    assert result["total"] == 1
    assert [item["name"] for item in result["items"]] == ["Beta"]
