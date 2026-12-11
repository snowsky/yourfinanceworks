"""The AI prompt-improvement loop must never put a broken prompt live.

SECRET_KEY=test python -m pytest tests/test_prompt_improvement_safety.py --noconftest
"""
import sys
from types import ModuleType, SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# tenant_database_manager reads the DB URL at import time; the loop only needs
# get_tenant_session, which each test patches.
if "core.services.tenant_database_manager" not in sys.modules:
    _stub = ModuleType("core.services.tenant_database_manager")
    _stub.tenant_db_manager = SimpleNamespace(get_tenant_session=None)
    sys.modules["core.services.tenant_database_manager"] = _stub

from commercial.prompt_management.models.prompt_improvement_job import PromptImprovementJob
from commercial.prompt_management.models.prompt_templates import PromptTemplate
from commercial.prompt_management.services import prompt_improvement_service as pis

ORIGINAL = """Extract the invoice fields from {{ text }}.
Return JSON with keys: invoice_number, total_amount, currency.
{% if hints %}Hints: {{ hints }}{% endif %}"""


# --- candidate cleaning -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "```\n" + ORIGINAL + "\n```",
        "```jinja\n" + ORIGINAL + "\n```",
        "Here is the improved prompt:\n\n" + ORIGINAL,
        "Improved prompt:\n" + ORIGINAL,
    ],
)
def test_clean_candidate_strips_wrappers(raw):
    assert pis.clean_candidate(raw) == ORIGINAL


def test_clean_candidate_keeps_plain_prompt():
    assert pis.clean_candidate("  " + ORIGINAL + "\n") == ORIGINAL


# --- candidate validation -----------------------------------------------------------


def test_valid_candidate_passes():
    candidate = ORIGINAL.replace("Extract", "Carefully extract")
    assert pis.validate_candidate(ORIGINAL, candidate) is None


def test_dropped_placeholder_is_rejected():
    candidate = "Extract the invoice fields. Return JSON with invoice_number, total_amount, currency. " * 3
    reason = pis.validate_candidate(ORIGINAL, candidate)
    assert reason and "text" in reason


def test_added_placeholder_is_rejected():
    reason = pis.validate_candidate(ORIGINAL, ORIGINAL + " {{ document_language }}")
    assert reason and "document_language" in reason


def test_unparseable_template_is_rejected():
    reason = pis.validate_candidate(ORIGINAL, ORIGINAL + " {% if %}")
    assert reason and "template" in reason.lower()


def test_truncated_candidate_is_rejected():
    long_original = ORIGINAL + "\n" + ("Rule: keep amounts as numbers.\n" * 40)
    reason = pis.validate_candidate(long_original, ORIGINAL)
    assert reason and "short" in reason.lower()


def test_empty_candidate_is_rejected():
    assert pis.validate_candidate(ORIGINAL, "   ")


def test_generation_prompt_tells_model_to_preserve_contract():
    assert "{{" in pis.GENERATION_SYSTEM_PROMPT  # mentions placeholder syntax
    lowered = pis.GENERATION_SYSTEM_PROMPT.lower()
    assert "placeholder" in lowered and "json key" in lowered


def test_generation_budget_scales_with_prompt_length():
    assert pis.generation_max_tokens("x" * 100) == 2000
    assert pis.generation_max_tokens("x" * 12000) > 2000
    assert pis.generation_max_tokens("x" * 10**6) == 8000


# --- judge parsing ------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply, passed",
    [
        ('{"passed": true, "reason": "ok"}', True),
        ('{"passed": "false", "reason": "no"}', False),  # was truthy before
        ('```json\n{"passed": "yes", "reason": "ok"}\n```', True),
        ('Sure! {"passed": false, "reason": "still wrong"}', False),
        ("not json at all", False),
        ('{"reason": "missing verdict"}', False),
    ],
)
@pytest.mark.asyncio
async def test_evaluate_result_is_strict(monkeypatch, reply, passed):
    svc = pis.PromptImprovementService.__new__(pis.PromptImprovementService)
    monkeypatch.setattr(svc, "_call_llm", lambda *a, **kw: reply, raising=False)
    result = await svc.evaluate_result({"total": 1}, "wrong total", "invoice_data_extraction")
    assert result["passed"] is passed
    assert isinstance(result["reason"], str)


# --- the loop -----------------------------------------------------------------------


@pytest.fixture
def tenant_db(monkeypatch):
    engine = create_engine("sqlite://")
    PromptTemplate.__table__.create(engine)
    PromptImprovementJob.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(pis.tenant_db_manager, "get_tenant_session", lambda tenant_id: factory)
    monkeypatch.setattr(pis.AIConfigService, "get_ai_config", lambda *a, **kw: {"provider_name": "openai"})
    db = factory()
    db.add(PromptTemplate(name="invoice_data_extraction", category="invoice", template_content=ORIGINAL,
                          output_format="json", version=1, is_active=True))
    job = PromptImprovementJob(prompt_name="invoice_data_extraction", user_message="total is wrong",
                               document_type="invoice", status="pending", max_iterations=3, user_id=7)
    db.add(job)
    db.commit()
    yield factory, job.id
    db.close()


def _patch_steps(monkeypatch, candidates, verdicts):
    candidates, verdicts = iter(candidates), iter(verdicts)

    async def generate(self, **kwargs):
        return next(candidates)

    async def test_doc(self, **kwargs):
        return {"total_amount": 10}

    async def evaluate(self, **kwargs):
        return next(verdicts)

    monkeypatch.setattr(pis.PromptImprovementService, "generate_improved_prompt", generate)
    monkeypatch.setattr(pis.PromptImprovementService, "test_prompt_on_document", test_doc)
    monkeypatch.setattr(pis.PromptImprovementService, "evaluate_result", evaluate)


def _rows(factory):
    db = factory()
    rows = db.query(PromptTemplate).order_by(PromptTemplate.version).all()
    job = db.query(PromptImprovementJob).one()
    return db, rows, job


@pytest.mark.asyncio
async def test_passing_candidate_is_saved_as_inactive_draft(monkeypatch, tenant_db):
    factory, job_id = tenant_db
    better = ORIGINAL.replace("Extract", "Carefully extract")
    _patch_steps(monkeypatch, ["Here is the improved prompt:\n" + better], [{"passed": True, "reason": "fixed"}])

    await pis.run_improvement_loop(job_id, tenant_id=1)

    db, rows, job = _rows(factory)
    assert job.status == "succeeded"
    assert [r.is_active for r in rows] == [True, False]  # live prompt untouched
    assert rows[1].template_content == better  # wrapper stripped
    assert job.final_prompt_version == rows[1].version
    assert "draft" in job.result_summary.lower() and "restore" in job.result_summary.lower()
    db.close()


@pytest.mark.asyncio
async def test_candidate_that_drops_placeholder_is_never_tested_or_saved(monkeypatch, tenant_db):
    factory, job_id = tenant_db
    broken = "Extract invoice fields and return JSON with invoice_number, total_amount, currency. " * 3
    better = ORIGINAL.replace("Extract", "Carefully extract")
    _patch_steps(monkeypatch, [broken, better], [{"passed": True, "reason": "fixed"}])

    await pis.run_improvement_loop(job_id, tenant_id=1)

    db, rows, job = _rows(factory)
    assert job.iteration_log[0]["evaluation"] == "fail"
    assert "text" in job.iteration_log[0]["reason"]
    assert rows[-1].template_content == better  # second, valid candidate saved
    assert len(rows) == 2
    db.close()


@pytest.mark.asyncio
async def test_unsaveable_draft_fails_the_job_instead_of_claiming_success(monkeypatch, tenant_db):
    factory, job_id = tenant_db
    better = ORIGINAL.replace("Extract", "Carefully extract")
    _patch_steps(monkeypatch, [better] * 3, [{"passed": True, "reason": "fixed"}] * 3)
    monkeypatch.setattr(pis.get_prompt_service(None).__class__, "update_prompt", lambda *a, **kw: None)

    await pis.run_improvement_loop(job_id, tenant_id=1)

    db, rows, job = _rows(factory)
    assert job.status != "succeeded"
    assert len(rows) == 1
    db.close()


@pytest.mark.asyncio
async def test_candidates_are_checked_against_the_live_prompt(monkeypatch, tenant_db):
    factory, job_id = tenant_db
    long_original = ORIGINAL + "\n" + ("Rule: keep amounts as numbers.\n" * 40)
    db = factory()
    db.query(PromptTemplate).one().template_content = long_original
    db.commit()
    db.close()
    shorter = long_original[: int(len(long_original) * 0.6)].rsplit("\n", 1)[0] + "\n{% if hints %}{{ hints }}{% endif %}"
    much_shorter = ORIGINAL + "\n" + ("Rule: keep amounts as numbers.\n" * 8)
    # Above 40% of `shorter` (the old, compounding reference) but below 40% of the live prompt.
    assert len(shorter) * 0.4 < len(much_shorter) < len(long_original) * 0.4
    _patch_steps(monkeypatch, [shorter, much_shorter, much_shorter],
                 [{"passed": False, "reason": "no"}] + [{"passed": True, "reason": "ok"}] * 2)

    await pis.run_improvement_loop(job_id, tenant_id=1)

    db, rows, job = _rows(factory)
    assert len(rows) == 1  # the truncated rewrite was never saved
    assert all("short" in entry["reason"] for entry in job.iteration_log[1:])
    db.close()
