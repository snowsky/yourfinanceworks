"""Summarizing a client's notes with AI."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from commercial.ai.routers.client_notes import summarize_client_notes
from core.models.models_per_tenant import Client, ClientNote

summarize = summarize_client_notes.__wrapped__
NOTE = "Wants the premium plan, budget is confidential"


@pytest.fixture
def ai_config():
    with patch(
        "commercial.ai.services.ai_config_service.AIConfigService.get_ai_config",
        return_value={
            "provider_name": "openai",
            "model_name": "test-model",
            "api_key": "unit-test",
            "provider_url": None,
        },
    ):
        yield


@pytest.fixture
def noted_client(db_session, create_test_user):
    user = create_test_user(email="notes@example.com")
    client = Client(name="Acme", email="acme@example.com")
    db_session.add(client)
    db_session.flush()
    db_session.add(ClientNote(client_id=client.id, user_id=user.id, note=NOTE))
    db_session.commit()
    return client


@pytest.mark.asyncio
async def test_notes_are_sent_to_the_model_and_the_summary_returned(
    db_session, noted_client, ai_config, caplog
):
    reply = MagicMock()
    reply.json.return_value = {"choices": [{"message": {"content": "Interested in premium."}}]}

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=reply) as post:
        with caplog.at_level(logging.DEBUG):
            result = await summarize(
                client_id=noted_client.id, language="French",
                db=db_session, current_user=SimpleNamespace(id=1),
            )

    assert result["success"] is True
    assert result["data"]["summary"] == "Interested in premium."
    prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert NOTE in prompt and "French" in prompt
    # What people write about clients stays out of the server log
    assert NOTE not in caplog.text


@pytest.mark.asyncio
async def test_a_client_without_notes_never_reaches_the_model(db_session, ai_config):
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as post:
        result = await summarize(
            client_id=999, language="English", db=db_session, current_user=SimpleNamespace(id=1)
        )

    assert result == {"success": False, "message": "No notes found to summarize."}
    post.assert_not_called()
