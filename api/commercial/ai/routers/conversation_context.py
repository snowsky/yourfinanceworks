"""Bounded conversation context from the authenticated user's tenant database."""
from datetime import datetime, timedelta, timezone

from core.models.models_per_tenant import AIChatHistory, Settings


def load_conversation_context(db, user_id: int, current_message: str) -> list[dict]:
    setting = db.query(Settings).filter(Settings.key == 'ai_chat_history_retention_days').first()
    try:
        days = max(1, min(30, int(setting.value))) if setting else 7
    except (TypeError, ValueError):
        days = 7
    rows = db.query(AIChatHistory).filter(
        AIChatHistory.user_id == user_id,
        AIChatHistory.created_at >= datetime.now(timezone.utc) - timedelta(days=days),
    ).order_by(AIChatHistory.created_at.desc(), AIChatHistory.id.desc()).limit(13).all()
    # The UI persists the current question before calling /chat.
    if rows and rows[0].sender == 'user' and rows[0].message == current_message:
        rows = rows[1:]
    result = []
    remaining = 12000
    for row in rows[:12]:
        if row.sender not in ('user', 'ai') or not row.message or remaining <= 0:
            continue
        content = row.message[:min(2000, remaining)]
        remaining -= len(content)
        result.append({'role': 'assistant' if row.sender == 'ai' else 'user', 'content': content})
    return list(reversed(result))


def normalize_history_roles(history: list[dict]) -> list[dict]:
    """Merge consecutive same-role turns (e.g. when an AI reply was never saved).

    Some providers reject transcripts that repeat a role. A leading assistant
    turn is kept: it is what follow-ups like "explain the second one" refer to.
    """
    cleaned: list[dict] = []
    for turn in history:
        role, content = turn.get('role'), turn.get('content') or ''
        if cleaned and cleaned[-1]['role'] == role:
            cleaned[-1] = {'role': role, 'content': f"{cleaned[-1]['content']}\n\n{content}"}
        else:
            cleaned.append({'role': role, 'content': content})
    return cleaned
