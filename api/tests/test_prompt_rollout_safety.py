"""Prompt rollout safety: default sync, customisation, drafts, sandboxing.

SECRET_KEY=test python -m pytest tests/test_prompt_rollout_safety.py --noconftest
Uses a real PromptService against in-memory SQLite (prompt_templates only).
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from commercial.prompt_management.models.prompt_templates import PromptTemplate
from commercial.prompt_management.services import prompt_service as ps
from core.constants.default_prompts import DEFAULT_PROMPT_TEMPLATES

NAME = "raw_text_extraction"
USER_ID = 7


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    PromptTemplate.__table__.create(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture
def service(db):
    return ps.PromptService(db)


@pytest.fixture
def shipped(monkeypatch):
    """Mutable copy of the shipped default for NAME."""
    original = next(t for t in DEFAULT_PROMPT_TEMPLATES if t["name"] == NAME)
    entry = dict(original)
    index = DEFAULT_PROMPT_TEMPLATES.index(original)
    DEFAULT_PROMPT_TEMPLATES[index] = entry
    yield entry
    DEFAULT_PROMPT_TEMPLATES[index] = original


def _latest_active(db, name=NAME):
    return (
        db.query(PromptTemplate)
        .filter(PromptTemplate.name == name, PromptTemplate.is_active.is_(True))
        .order_by(PromptTemplate.version.desc())
        .first()
    )


# --- startup sync ---------------------------------------------------------------


def test_sync_inserts_with_base_sha(service, db, shipped):
    service.sync_default_prompts()
    row = _latest_active(db)
    assert row.template_content == shipped["template_content"]
    assert row.based_on_default_sha == ps.default_prompt_sha(shipped["template_content"])
    assert row.created_by is None


def test_sync_updates_system_rows_with_all_fields(service, db, shipped):
    service.sync_default_prompts()
    shipped["template_content"] = "NEW DEFAULT {{ text }}"
    shipped["default_values"] = {"x": 1}
    result = service.sync_default_prompts()
    row = _latest_active(db)
    assert row.template_content == "NEW DEFAULT {{ text }}"
    assert row.default_values == {"x": 1}
    assert row.based_on_default_sha == ps.default_prompt_sha("NEW DEFAULT {{ text }}")
    assert result["updated"] == 1


def test_sync_never_overwrites_customised_prompt(service, db, shipped):
    service.sync_default_prompts()
    service.update_prompt(NAME, {"template_content": "MY CUSTOM {{ text }}"}, updated_by=USER_ID)
    shipped["template_content"] = "NEW DEFAULT {{ text }}"

    result = service.sync_default_prompts()

    row = _latest_active(db)
    assert row.template_content == "MY CUSTOM {{ text }}"
    assert result["customized"] == 1
    assert ps.default_update_available(row) is True


def test_customised_prompt_without_newer_default_has_no_update(service, db, shipped):
    service.sync_default_prompts()
    row = service.update_prompt(NAME, {"template_content": "MY CUSTOM {{ text }}"}, updated_by=USER_ID)
    assert ps.is_customized(row) is True
    assert ps.default_update_available(row) is False


def test_legacy_customised_row_without_base_is_backfilled_when_equal(service, db, shipped):
    # Before this change the sync reverted customisations on every restart, so
    # legacy user rows usually hold the current default text with no base sha.
    db.add(PromptTemplate(
        name=NAME, category="generic", template_content=shipped["template_content"],
        output_format="text", version=3, is_active=True, created_by=USER_ID,
    ))
    db.commit()
    service.sync_default_prompts()
    row = _latest_active(db)
    assert row.based_on_default_sha == ps.default_prompt_sha(shipped["template_content"])
    assert ps.default_update_available(row) is False


def test_legacy_customised_row_is_baselined_then_flags_only_later_defaults(service, db, shipped):
    # Customised before base tracking: no badge for today's default...
    db.add(PromptTemplate(
        name=NAME, category="generic", template_content="legacy custom {{ text }}",
        output_format="text", version=3, is_active=True, created_by=USER_ID,
    ))
    db.commit()
    assert ps.default_update_available(_latest_active(db)) is False  # unknown base: no guess
    service.sync_default_prompts()
    row = _latest_active(db)
    assert row.template_content == "legacy custom {{ text }}"
    assert ps.default_update_available(row) is False
    # ...but a default shipped afterwards is flagged.
    shipped["template_content"] = "NEW DEFAULT {{ text }}"
    assert ps.default_update_available(row) is True


def test_create_prompt_under_shipped_name_records_base(service, db, shipped):
    row = service.create_prompt(
        name=NAME, category="generic", template_content="mine {{ text }}", created_by=USER_ID,
    )
    assert row.based_on_default_sha == ps.default_prompt_sha(shipped["template_content"])
    assert ps.default_update_available(row) is False


# --- reset / update / restore -----------------------------------------------------


def test_reset_uses_latest_shipped_default_and_resumes_sync(service, db, shipped):
    service.sync_default_prompts()
    service.update_prompt(NAME, {"template_content": "MY CUSTOM {{ text }}"}, updated_by=USER_ID)
    shipped["template_content"] = "NEW DEFAULT {{ text }}"

    reset = service.reset_prompt_to_default(NAME, updated_by=USER_ID)

    assert reset.template_content == "NEW DEFAULT {{ text }}"
    assert ps.is_customized(reset) is False
    assert reset.updated_by == USER_ID
    shipped["template_content"] = "NEWER DEFAULT {{ text }}"
    service.sync_default_prompts()
    assert _latest_active(db).template_content == "NEWER DEFAULT {{ text }}"


def test_reset_works_after_version_one_was_deactivated(service, db, shipped):
    service.sync_default_prompts()
    for i in range(6):  # version limit deactivates v1
        service.update_prompt(NAME, {"template_content": f"edit {i} {{{{ text }}}}"}, updated_by=USER_ID)
    assert db.query(PromptTemplate).filter_by(name=NAME, version=1).one().is_active is False
    assert service.reset_prompt_to_default(NAME, updated_by=USER_ID) is not None


def test_edit_after_draft_builds_on_active_version_and_stays_active(service, db, shipped):
    service.sync_default_prompts()
    service.update_prompt(NAME, {"template_content": "DRAFT {{ text }}", "is_active": False}, updated_by=USER_ID)
    assert _latest_active(db).template_content == shipped["template_content"]  # draft not live

    edited = service.update_prompt(NAME, {"description": "tweaked"}, updated_by=USER_ID)

    assert edited.is_active is True
    assert edited.template_content == shipped["template_content"]  # not the draft's text
    assert _latest_active(db).description == "tweaked"


def test_restore_activates_draft_and_keeps_base(service, db, shipped):
    service.sync_default_prompts()
    draft = service.update_prompt(NAME, {"template_content": "DRAFT {{ text }}", "is_active": False}, updated_by=USER_ID)
    restored = service.restore_prompt_version(NAME, draft.version, updated_by=USER_ID)
    assert restored.is_active is True
    assert _latest_active(db).template_content == "DRAFT {{ text }}"
    assert restored.based_on_default_sha == ps.default_prompt_sha(shipped["template_content"])


# --- sandboxed rendering ------------------------------------------------------------


def test_render_blocks_template_injection(service):
    evil = PromptTemplate(name="x", template_content="{{ ''.__class__.__mro__[1].__subclasses__() }}")
    rendered = service._render_template(evil, {})
    assert "subclasses" in rendered or rendered == ""  # never evaluated
    assert "<class" not in rendered


def test_render_still_supports_normal_templates(service):
    tpl = PromptTemplate(name="x", template_content="Hi {{ name }}{% if n %} ({{ n }}){% endif %}")
    assert service._render_template(tpl, {"name": "A", "n": 2}) == "Hi A (2)"
