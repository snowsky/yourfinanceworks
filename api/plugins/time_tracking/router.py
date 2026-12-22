"""
Time Tracking Plugin — FastAPI Routers

Two APIRouter instances:
  - projects_router  (mounted at /api/v1/projects)
  - time_entries_router (mounted at /api/v1/time-entries)

All routes require authentication via `get_current_user`.
Multi-tenant isolation is via `get_db` which returns the tenant-specific DB session.
"""

from __future__ import annotations

import io
import csv
import json
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func

from core.utils.advisory_lock import LockTimeout, lock_until_commit
from core.utils.invoice import generate_invoice_number

from core.models.database import get_db
from core.models.models import MasterUser
from .invoice_attribution import record_project_invoice_sources
from .cost_models import ProjectInvoiceSource
from core.models.models_per_tenant import Client, Invoice, InvoiceItem, Expense
from core.routers.auth import get_current_user
from core.utils.audit import log_audit_event
from core.utils.rbac import is_admin, require_admin, require_non_viewer

from .cost_service import snapshot_entry_cost
from .models import Project, ProjectCustomField, ProjectKanbanColumn, ProjectTask, TimeEntry
from .schemas import (
    ProjectCreate, ProjectUpdate, ProjectResponse,
    ProjectTaskCreate, ProjectTaskUpdate, ProjectTaskResponse,
    KanbanColumnResponse, KanbanColumnUpdate, KanbanReorderRequest, ProjectKanbanResponse,
    ProjectCustomFieldCreate, ProjectCustomFieldUpdate, ProjectCustomFieldResponse,
    TimeEntryCreate, TimeEntryUpdate, TimeEntryResponse,
    TimerStartRequest, TimerStopRequest, TimerActiveResponse,
    ProjectSummaryResponse, UnbilledItemsResponse,
    UnbilledTimeEntry, UnbilledExpense,
    ProjectInvoiceRequest, ProjectInvoiceResponse,
    TimeImportError, TimeImportResponse,
    MAX_HOURLY_RATE,
)

logger = logging.getLogger(__name__)

# An entry can be put on an invoice only when it is finished and billable.
BILLABLE_ENTRY_STATUSES = ("logged", "approved")

DEFAULT_KANBAN_COLUMNS = [
    {"key": "backlog", "name": "Backlog", "position": 0},
    {"key": "todo", "name": "To Do", "position": 1},
    {"key": "in_progress", "name": "In Progress", "position": 2},
    {"key": "review", "name": "Review", "position": 3},
    {"key": "done", "name": "Done", "position": 4},
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _enrich_project(project: Project, db: Session, show_amounts: bool = True) -> dict:
    """Add client_name and aggregated stats to a project dict."""
    client = db.query(Client).filter(Client.id == project.client_id).first()
    hours_agg = (
        db.query(func.sum(TimeEntry.duration_minutes))
        .filter(TimeEntry.project_id == project.id, TimeEntry.status != "in_progress")
        .scalar()
    ) or 0
    amount_agg = (
        db.query(func.sum(TimeEntry.amount))
        .filter(TimeEntry.project_id == project.id, TimeEntry.invoiced.is_(False))
        .scalar()
    ) or 0.0

    data = {
        "id": project.id,
        "client_id": project.client_id,
        "name": project.name,
        "description": project.description,
        "billing_method": project.billing_method,
        "hourly_rate": project.hourly_rate,
        "fixed_amount": project.fixed_amount,
        "budget_hours": project.budget_hours,
        "budget_amount": project.budget_amount,
        "status": project.status,
        "currency": project.currency,
        "created_by": project.created_by,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "client_name": client.name if client else None,
        "total_hours_logged": round(hours_agg / 60.0, 2) if hours_agg else 0.0,
        "total_amount_logged": round(float(amount_agg), 2) if show_amounts else 0.0,
    }
    return data


def _task_with_actual_hours(task: ProjectTask, db: Session) -> dict:
    actual_minutes = (
        db.query(func.sum(TimeEntry.duration_minutes))
        .filter(TimeEntry.task_id == task.id, TimeEntry.status != "in_progress")
        .scalar()
    ) or 0
    data = {
        "id": task.id,
        "project_id": task.project_id,
        "name": task.name,
        "description": task.description,
        "estimated_hours": task.estimated_hours,
        "hourly_rate": task.hourly_rate,
        "status": task.status,
        "kanban_status": task.kanban_status or "todo",
        "kanban_position": task.kanban_position or 0,
        "priority": task.priority,
        "due_date": task.due_date,
        "custom_fields": task.custom_fields or {},
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "actual_hours": round(actual_minutes / 60.0, 2),
    }
    return data


def _ensure_default_kanban_columns(project_id: int, db: Session) -> List[ProjectKanbanColumn]:
    columns = (
        db.query(ProjectKanbanColumn)
        .filter(ProjectKanbanColumn.project_id == project_id)
        .order_by(ProjectKanbanColumn.position.asc(), ProjectKanbanColumn.id.asc())
        .all()
    )
    if columns:
        return columns

    now = datetime.now(timezone.utc)
    for column in DEFAULT_KANBAN_COLUMNS:
        db.add(ProjectKanbanColumn(project_id=project_id, created_at=now, updated_at=now, **column))
    db.commit()
    return (
        db.query(ProjectKanbanColumn)
        .filter(ProjectKanbanColumn.project_id == project_id)
        .order_by(ProjectKanbanColumn.position.asc(), ProjectKanbanColumn.id.asc())
        .all()
    )


def _next_task_position(project_id: int, kanban_status: str, db: Session) -> int:
    current_max = (
        db.query(func.max(ProjectTask.kanban_position))
        .filter(ProjectTask.project_id == project_id, ProjectTask.kanban_status == kanban_status)
        .scalar()
    )
    return int(current_max or 0) + 1


def _enrich_time_entry(entry: TimeEntry, db: Session) -> dict:
    """Add project_name, task_name, client_name to a time entry dict."""
    project = db.query(Project).filter(Project.id == entry.project_id).first()
    task = db.query(ProjectTask).filter(ProjectTask.id == entry.task_id).first() if entry.task_id else None
    client = db.query(Client).filter(Client.id == entry.client_id).first() if entry.client_id else None
    return {
        "id": entry.id,
        "project_id": entry.project_id,
        "task_id": entry.task_id,
        "user_id": entry.user_id,
        "client_id": entry.client_id,
        "description": entry.description,
        "notes": entry.notes,
        "started_at": entry.started_at,
        "ended_at": entry.ended_at,
        "duration_minutes": entry.duration_minutes,
        "hourly_rate": entry.hourly_rate,
        "billable": entry.billable,
        "amount": entry.amount,
        "status": entry.status,
        "invoiced": entry.invoiced,
        "invoice_id": entry.invoice_id,
        "invoice_number": entry.invoice_number,
        "created_at": entry.created_at,
        "updated_at": entry.updated_at,
        "hours": entry.hours,
        "project_name": project.name if project else None,
        "task_name": task.name if task else None,
        "client_name": client.name if client else None,
    }


def _sees_all_entries(user: MasterUser) -> bool:
    """Admins see everyone's time; everyone else sees their own."""
    return is_admin(user) or bool(getattr(user, "is_superuser", False))


def _scope_entries(query, user: MasterUser):
    return query if _sees_all_entries(user) else query.filter(TimeEntry.user_id == user.id)


def _entry_or_404(db: Session, entry_id: int, user: MasterUser) -> TimeEntry:
    """An entry the caller may act on.  Someone else's entry looks like a missing one."""
    entry = _scope_entries(db.query(TimeEntry), user).filter(TimeEntry.id == entry_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Time entry not found")
    return entry


def _refuse_if_invoiced(entry: TimeEntry) -> None:
    if entry.invoiced or entry.invoice_id is not None or entry.status == "invoiced":
        raise HTTPException(
            status_code=409,
            detail="This time entry is on an invoice. Delete or cancel the invoice to change it.",
        )


def _entry_rate(requested: Optional[float], task: Optional[ProjectTask], project: Project, user: MasterUser) -> float:
    """The rate an entry is billed at: the task's, else the project's.

    An admin may override it with a positive rate.  Anyone else's rate is ignored, so
    nobody can bill their own time at a rate they chose.
    """
    if requested and requested > 0 and _sees_all_entries(user):
        return min(float(requested), MAX_HOURLY_RATE)
    return _resolve_hourly_rate(None, task, project)


def _guard_rates(user: MasterUser, requested: Dict[str, Any], current: Any = None) -> None:
    """Billing terms are set by admins.

    Entries are billed at the task's or project's rate, so letting anyone set those
    would let them choose their own rate one step removed.  The same goes for clearing a
    rate, and for changing the currency or billing method an existing rate is read in.
    Sending back the value that is already there is not a change.

    A new project or task has nothing to compare with: a rate or fixed price on it is
    admin-only, while its currency and billing method are the creator's to choose.
    """
    if _sees_all_entries(user):
        return
    fields = ("hourly_rate", "fixed_amount") if current is None else (
        "hourly_rate", "fixed_amount", "currency", "billing_method")
    for field in fields:
        if field not in requested:
            continue
        value = requested[field]
        if current is None:
            if value is None:
                continue
        elif getattr(current, field, None) == value:
            continue
        raise HTTPException(status_code=403, detail="Only an admin can change billing rates and terms")


def _import_rate(value: Any, user: MasterUser) -> Optional[float]:
    """A rate from an imported file: bounded, and only used when an admin imports it."""
    return _parse_rate(value) if _sees_all_entries(user) else None


def _parse_rate(value: Any) -> Optional[float]:
    """A rate from an imported file, or None when it is missing or out of range."""
    rate = _parse_float(value)
    return rate if rate is not None and 0 <= rate <= MAX_HOURLY_RATE else None


def _csv_cell(value: Any) -> Any:
    """Keep spreadsheet programs from running a text cell as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


TIME_IMPORT_FIELD_ALIASES = {
    "client_id": ["client_id", "client id"],
    "client_name": ["client", "client_name", "client name", "customer", "customer_name", "customer name"],
    "project_id": ["project_id", "project id"],
    "project_name": ["project", "project_name", "project name", "job", "job_name", "job name"],
    "task_name": ["task", "task_name", "task name", "activity", "service"],
    "description": ["description", "desc", "work", "work performed", "memo"],
    "notes": ["notes", "note"],
    "date": ["date", "work_date", "work date", "entry_date", "entry date"],
    "started_at": ["started_at", "started at", "start_datetime", "start datetime", "start date"],
    "ended_at": ["ended_at", "ended at", "end_datetime", "end datetime", "end date"],
    "start_time": ["start", "start_time", "start time", "from"],
    "end_time": ["end", "end_time", "end time", "to"],
    "duration_minutes": ["duration_minutes", "duration minutes", "minutes", "mins"],
    "hours": ["hours", "hrs", "duration_hours", "duration hours", "time", "duration"],
    "hourly_rate": ["hourly_rate", "hourly rate", "rate", "bill rate", "billing rate"],
    "billable": ["billable", "is_billable", "is billable"],
    "currency": ["currency"],
    "billing_method": ["billing_method", "billing method"],
}


def _parse_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_int(value: Any) -> Optional[int]:
    parsed = _parse_float(value)
    return int(parsed) if parsed is not None else None


def _parse_bool(value: Any, default: bool = True) -> bool:
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "y", "billable"}


def _parse_datetime(value: Any) -> Optional[datetime]:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    for candidate in (text, text.replace("Z", "+00:00")):
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M %p", "%m/%d/%y %I:%M %p"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def _parse_date(value: Any) -> Optional[datetime]:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.combine(datetime.strptime(text, fmt).date(), time.min, tzinfo=timezone.utc)
        except ValueError:
            pass
    return _parse_datetime(text)


def _parse_time(value: Any) -> Optional[time]:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            pass
    return None


def _canonicalize_csv_rows(csv_content: str, field_mapping: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_content))
    if not reader.fieldnames:
        return []

    header_map = {header: header.strip().lower().replace("_", " ") for header in reader.fieldnames if header}
    rows: List[Dict[str, Any]] = []
    for raw in reader:
        normalized: Dict[str, Any] = {}
        for canonical, aliases in TIME_IMPORT_FIELD_ALIASES.items():
            for source, lowered in header_map.items():
                if lowered in aliases:
                    normalized[canonical] = raw.get(source)
                    break
        for canonical, source in (field_mapping or {}).items():
            if canonical in TIME_IMPORT_FIELD_ALIASES and source in raw:
                normalized[canonical] = raw.get(source)
        rows.append(normalized)
    return rows


def _apply_task_name_column_override(
    csv_content: str,
    rows: List[Dict[str, Any]],
    task_name_column: Optional[str],
) -> List[Dict[str, Any]]:
    if not task_name_column:
        return rows

    reader = csv.DictReader(io.StringIO(csv_content))
    headers = reader.fieldnames or []
    if task_name_column not in headers:
        raise HTTPException(status_code=400, detail="Selected task name column was not found in the CSV")

    for normalized, raw in zip(rows, reader):
        normalized["task_name"] = raw.get(task_name_column)
    return rows


def _extract_json_object(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```", 2)[1]
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            return json.loads(cleaned[start:end + 1])
        raise


def _normalize_rows_with_ai(csv_content: str, db: Session) -> Optional[List[Dict[str, Any]]]:
    try:
        from commercial.ai.services.ai_config_service import AIConfigService

        ai_config = AIConfigService.get_ai_config(db, component="ocr", require_ocr=False)
        if not ai_config:
            return None

        provider = (ai_config.get("provider_name") or "").lower()
        model_name = ai_config.get("model_name")
        reader = csv.DictReader(io.StringIO(csv_content))
        headers = reader.fieldnames or []
        sample_rows = []
        for _, row in zip(range(5), reader):
            sample_rows.append(row)

        prompt = f"""
Map this CSV's column headers to time tracking import fields. Return JSON only.

Return this exact shape:
{{"mapping":{{"client_id":null,"client_name":null,"project_id":null,"project_name":null,"task_name":null,"description":null,"notes":null,"date":null,"started_at":null,"ended_at":null,"start_time":null,"end_time":null,"duration_minutes":null,"hours":null,"hourly_rate":null,"billable":null,"currency":null,"billing_method":null}}}}

Rules:
- Each mapping value must be one exact source header from the CSV, or null.
- Prefer project_id/client_id over names only when the source column contains numeric IDs.
- Use date plus start_time/end_time when the CSV has separate date and time columns.
- Use started_at/ended_at when the CSV has full datetime columns.
- Do not invent headers that are not in the CSV.

CSV headers:
{json.dumps(headers)}

Sample rows:
{json.dumps(sample_rows, default=str)}
"""
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            llm = ChatOpenAI(
                api_key=ai_config.get("api_key"),
                model=model_name,
                temperature=0.0,
                max_tokens=6000,
                model_kwargs={"response_format": {"type": "json_object"}},
            )
        elif provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            from core.utils.llm_structured import claude_rejects_sampling

            # Current Claude models return a 400 when temperature is sent.
            sampling = {} if claude_rejects_sampling(model_name) else {"temperature": 0.0}
            llm = ChatAnthropic(
                api_key=ai_config.get("api_key"),
                model=model_name,
                max_tokens=6000,
                **sampling,
            )
        elif provider == "ollama":
            from langchain_ollama import OllamaLLM

            llm = OllamaLLM(
                base_url=ai_config.get("provider_url", "http://localhost:11434"),
                model=model_name,
                temperature=0.0,
                num_predict=6000,
            )
        else:
            return None

        response = llm.invoke(prompt)
        response_text = response.content if hasattr(response, "content") else str(response)
        payload = _extract_json_object(response_text)
        raw_mapping = payload.get("mapping")
        if not isinstance(raw_mapping, dict):
            return None

        valid_headers = set(headers)
        field_mapping = {
            str(canonical): str(source)
            for canonical, source in raw_mapping.items()
            if source in valid_headers and canonical in TIME_IMPORT_FIELD_ALIASES
        }
        if not field_mapping:
            return None
        logger.info("AI time import header mapping: %s", field_mapping)
        return _canonicalize_csv_rows(csv_content, field_mapping)
    except Exception as exc:
        logger.warning("AI time import normalization failed: %s", exc)
        return None


def _find_client_by_name(db: Session, name: str) -> Optional[Client]:
    target = name.strip().lower()
    for client in db.query(Client).all():
        if (client.name or "").strip().lower() == target:
            return client
    return None


def _find_project(
    db: Session,
    project_name: str,
    client_id: int,
    statuses: Optional[set[str]] = None,
) -> Optional[Project]:
    target = project_name.strip().lower()
    query = db.query(Project).filter(Project.client_id == client_id)
    if statuses is not None:
        query = query.filter(Project.status.in_(statuses))
    for project in query.all():
        if project.name.strip().lower() == target:
            return project
    return None


def _find_project_by_name(
    db: Session,
    project_name: str,
    statuses: Optional[set[str]] = None,
) -> Optional[Project]:
    target = project_name.strip().lower()
    query = db.query(Project)
    if statuses is not None:
        query = query.filter(Project.status.in_(statuses))
    for project in query.all():
        if project.name.strip().lower() == target:
            return project
    return None


def _get_or_create_import_client(db: Session, current_user: MasterUser, now: datetime, currency: str) -> tuple[Client, bool]:
    client = _find_client_by_name(db, "Imported Time")
    if client:
        return client, False

    client = Client(
        name="Imported Time",
        preferred_currency=currency,
        source="time_import",
        owner_user_id=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(client)
    db.flush()
    return client, True


def _project_name_from_import_file(filename: Optional[str]) -> str:
    if not filename:
        return "Imported Time"
    name = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if name.lower().endswith(".csv"):
        name = name[:-4]
    return name.strip() or "Imported Time"


def _project_name_from_import_row(row: Dict[str, Any], row_number: int) -> str:
    for field in ("description", "task_name", "notes"):
        value = str(row.get(field) or "").strip()
        if value:
            return f"Row {row_number} - {value}"[:120]
    date_value = str(row.get("date") or row.get("started_at") or "").strip()
    if date_value:
        return f"Row {row_number} - Imported Time {date_value}"[:120]
    return f"Imported Time Row {row_number}"


def _client_id_for_import_row(
    db: Session,
    row: Dict[str, Any],
    current_user: MasterUser,
    now: datetime,
    result: TimeImportResponse,
) -> int:
    client_id = _parse_int(row.get("client_id"))
    if client_id:
        client = db.query(Client).filter(Client.id == client_id).first()
        if not client:
            raise ValueError(f"Client #{client_id} was not found")
        return client.id

    client_name = str(row.get("client_name") or "").strip()
    if client_name:
        client = _find_client_by_name(db, client_name)
        if not client:
            client = Client(
                name=client_name,
                preferred_currency=(str(row.get("currency") or "USD").strip().upper()[:3] or "USD"),
                source="time_import",
                owner_user_id=current_user.id,
                created_at=now,
                updated_at=now,
            )
            db.add(client)
            db.flush()
            result.created_clients += 1
        return client.id

    currency = str(row.get("currency") or "USD").strip().upper()[:3] or "USD"
    client, created_import_client = _get_or_create_import_client(db, current_user, now, currency)
    if created_import_client:
        result.created_clients += 1
    return client.id


def _get_or_create_import_project(
    db: Session,
    project_name: str,
    client_id: int,
    row: Dict[str, Any],
    current_user: MasterUser,
    now: datetime,
    created_project_ids: set[int],
    reused_project_ids: set[int],
    reuse_existing: bool = True,
) -> Project:
    if reuse_existing:
        project = _find_project(db, project_name, client_id, statuses={"active"})
        if project:
            reused_project_ids.add(project.id)
            return project

    currency = str(row.get("currency") or "USD").strip().upper()[:3] or "USD"
    project = Project(
        client_id=client_id,
        name=project_name,
        billing_method=str(row.get("billing_method") or "hourly").strip() or "hourly",
        hourly_rate=_import_rate(row.get("hourly_rate"), current_user),
        status="active",
        currency=currency,
        created_by=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(project)
    db.flush()
    created_project_ids.add(project.id)
    return project


def _find_task(db: Session, project_id: int, task_name: str) -> Optional[ProjectTask]:
    target = task_name.strip().lower()
    for task in db.query(ProjectTask).filter(ProjectTask.project_id == project_id).all():
        if task.name.strip().lower() == target:
            return task
    return None


def _resolve_hourly_rate(row_rate: Optional[float], task: Optional[ProjectTask], project: Project) -> float:
    if row_rate is not None:
        return row_rate
    if task and task.hourly_rate is not None:
        return task.hourly_rate
    if project.hourly_rate is not None:
        return project.hourly_rate
    return 0.0


def _reprice_zero_rate_project_entries(project: Project, db: Session, now: datetime) -> int:
    if project.hourly_rate is None:
        return 0

    entries = (
        db.query(TimeEntry)
        .filter(
            TimeEntry.project_id == project.id,
            TimeEntry.invoiced.is_(False),
            TimeEntry.status != "in_progress",
            TimeEntry.hourly_rate == 0,
        )
        .all()
    )

    updated = 0
    for entry in entries:
        task = db.query(ProjectTask).filter(ProjectTask.id == entry.task_id).first() if entry.task_id else None
        if task and task.hourly_rate is not None:
            continue
        entry.hourly_rate = project.hourly_rate
        entry.compute_amount()
        entry.updated_at = now
        updated += 1
    return updated


# ---------------------------------------------------------------------------
# Projects Router
# ---------------------------------------------------------------------------

projects_router = APIRouter()


@projects_router.post("", response_model=ProjectResponse, status_code=201)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Create a new project linked to a client."""
    require_non_viewer(current_user, "create projects")
    _guard_rates(current_user, payload.model_dump())
    client = db.query(Client).filter(Client.id == payload.client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    project = Project(
        **payload.model_dump(),
        created_by=current_user.id,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(project)
    db.commit()
    db.refresh(project)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="CREATE",
        resource_type="project",
        resource_id=str(project.id),
        resource_name=project.name,
        details=payload.model_dump(),
        status="success"
    )

    return _enrich_project(project, db)


@projects_router.get("", response_model=List[ProjectResponse])
def list_projects(
    status: Optional[str] = Query(None),
    client_id: Optional[int] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """List all projects with optional filters."""
    q = db.query(Project)
    if status:
        q = q.filter(Project.status == status)
    if client_id:
        q = q.filter(Project.client_id == client_id)
    projects = q.order_by(Project.created_at.desc()).offset(skip).limit(limit).all()
    show_amounts = getattr(current_user, "role", None) != "viewer"
    return [_enrich_project(p, db, show_amounts) for p in projects]


@projects_router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return _enrich_project(project, db, getattr(current_user, "role", None) != "viewer")


@projects_router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: int,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change projects")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    changes = payload.model_dump(exclude_unset=True)
    _guard_rates(current_user, changes, project)
    # Archiving is admin-only here just as it is on the DELETE route (which archives too).
    if changes.get("status") == "archived" and project.status != "archived":
        require_admin(current_user, "archive projects")
    for field, value in changes.items():
        if field == "client_id" and value is not None:
            client = db.query(Client).filter(Client.id == value).first()
            if not client:
                raise HTTPException(status_code=404, detail="Client not found")
        setattr(project, field, value)
    now = datetime.now(timezone.utc)
    project.updated_at = now
    repriced_entries = 0
    if "hourly_rate" in changes:
        repriced_entries = _reprice_zero_rate_project_entries(project, db, now)
    db.commit()
    db.refresh(project)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="UPDATE",
        resource_type="project",
        resource_id=str(project.id),
        resource_name=project.name,
        details={**changes, "repriced_time_entries": repriced_entries},
        status="success"
    )

    return _enrich_project(project, db)


@projects_router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Soft-delete: sets status to 'archived'."""
    require_admin(current_user, "archive projects")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    project.status = "archived"
    project.updated_at = datetime.now(timezone.utc)
    db.commit()

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="DELETE",
        resource_type="project",
        resource_id=str(project.id),
        resource_name=project.name,
        details={"status": "archived"},
        status="success"
    )


@projects_router.get("/{project_id}/summary", response_model=ProjectSummaryResponse)
def get_project_summary(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Return KPI summary for a project."""
    require_non_viewer(current_user, "view project billing totals")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    client = db.query(Client).filter(Client.id == project.client_id).first()

    # Aggregate time entries (logged/approved only, not in_progress)
    total_minutes = (
        db.query(func.sum(TimeEntry.duration_minutes))
        .filter(TimeEntry.project_id == project_id, TimeEntry.status != "in_progress")
        .scalar()
    ) or 0
    total_amount = (
        db.query(func.sum(TimeEntry.amount))
        .filter(TimeEntry.project_id == project_id, TimeEntry.status != "in_progress")
        .scalar()
    ) or 0.0
    total_expenses = (
        db.query(func.sum(Expense.amount))
        .filter(getattr(Expense, "project_id", None) == project_id)
        .scalar()
    ) or 0.0

    # Unbilled
    unbilled_minutes = (
        db.query(func.sum(TimeEntry.duration_minutes))
        .filter(
            TimeEntry.project_id == project_id,
            TimeEntry.invoiced.is_(False),
            TimeEntry.status != "in_progress",
        )
        .scalar()
    ) or 0
    unbilled_amount = (
        db.query(func.sum(TimeEntry.amount))
        .filter(
            TimeEntry.project_id == project_id,
            TimeEntry.invoiced.is_(False),
            TimeEntry.status != "in_progress",
        )
        .scalar()
    ) or 0.0

    total_hours = round(total_minutes / 60.0, 2)
    unbilled_hours = round(unbilled_minutes / 60.0, 2)

    hours_pct = None
    if project.budget_hours and project.budget_hours > 0:
        hours_pct = round((total_hours / project.budget_hours) * 100, 1)

    budget_pct = None
    if project.budget_amount and project.budget_amount > 0:
        budget_pct = round((float(total_amount) / project.budget_amount) * 100, 1)

    return ProjectSummaryResponse(
        project_id=project.id,
        project_name=project.name,
        client_id=project.client_id,
        client_name=client.name if client else None,
        status=project.status,
        billing_method=project.billing_method,
        budget_hours=project.budget_hours,
        budget_amount=project.budget_amount,
        total_hours_logged=total_hours,
        total_amount_logged=round(float(total_amount), 2),
        total_expenses=round(float(total_expenses), 2),
        unbilled_hours=unbilled_hours,
        unbilled_amount=round(float(unbilled_amount), 2),
        hours_used_pct=hours_pct,
        budget_used_pct=budget_pct,
    )


@projects_router.get("/{project_id}/unbilled", response_model=UnbilledItemsResponse)
def get_unbilled_items(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Return all unbilled time entries and expenses for a project."""
    require_non_viewer(current_user, "view unbilled items")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    entries = (
        db.query(TimeEntry)
        .filter(
            TimeEntry.project_id == project_id,
            TimeEntry.invoiced.is_(False),
            TimeEntry.billable.is_(True),
            TimeEntry.status.in_(BILLABLE_ENTRY_STATUSES),
        )
        .all()
    )

    # Expenses tagged to this project — handles case where project_id column may not exist
    expenses = []
    try:
        expenses = (
            db.query(Expense)
            .filter(
                getattr(Expense, "project_id") == project_id,  # noqa: B009
                getattr(Expense, "invoiced", False) == False,  # noqa: E712,B009
                Expense.is_deleted.is_(False),
            )
            .all()
        )
    except Exception:
        pass

    time_items = []
    for e in entries:
        task = db.query(ProjectTask).filter(ProjectTask.id == e.task_id).first() if e.task_id else None
        time_items.append(
            UnbilledTimeEntry(
                id=e.id,
                task_name=task.name if task else None,
                description=e.description,
                started_at=e.started_at,
                hours=e.hours,
                hourly_rate=e.hourly_rate,
                amount=e.amount or 0.0,
                billable=e.billable,
            )
        )

    expense_items = [
        UnbilledExpense(
            id=exp.id,
            category=getattr(exp, "category", None),
            vendor=getattr(exp, "vendor", None),
            expense_date=str(getattr(exp, "expense_date", "")),
            amount=float(getattr(exp, "amount", 0) or 0),
            currency=getattr(exp, "currency", None),
        )
        for exp in expenses
    ]

    total_time = sum(i.amount for i in time_items)
    total_expense = sum(i.amount for i in expense_items)

    return UnbilledItemsResponse(
        project_id=project_id,
        time_entries=time_items,
        expenses=expense_items,
        total_time_amount=round(total_time, 2),
        total_expense_amount=round(total_expense, 2),
        grand_total=round(total_time + total_expense, 2),
    )


@projects_router.post("/{project_id}/invoice", response_model=ProjectInvoiceResponse, status_code=201)
def create_invoice_from_project(
    project_id: int,
    payload: ProjectInvoiceRequest,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Generate an invoice from selected unbilled time entries and expenses."""
    require_non_viewer(current_user, "create invoices")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if not payload.time_entry_ids and not payload.expense_ids:
        raise HTTPException(status_code=400, detail="No items selected for invoicing")

    # Fetch selected time entries.  The rows are locked so that two requests cannot put the
    # same entry on two invoices; the second one waits, then finds it already billed.
    time_entries = (
        db.query(TimeEntry)
        .filter(
            TimeEntry.id.in_(payload.time_entry_ids),
            TimeEntry.project_id == project_id,
            TimeEntry.invoiced.is_(False),
        )
        .with_for_update()
        .all()
    )

    expenses = (
        db.query(Expense).filter(Expense.id.in_(payload.expense_ids), Expense.project_id == project_id,
                                 Expense.invoiced.is_(False), Expense.is_deleted.is_(False))
        .with_for_update().all()
        if payload.expense_ids else []
    )
    if ({e.id for e in time_entries} != set(payload.time_entry_ids)
            or {e.id for e in expenses} != set(payload.expense_ids)):
        raise HTTPException(400, "Selected sources must be unbilled records in this project")
    if any(not e.billable or e.status not in BILLABLE_ENTRY_STATUSES for e in time_entries):
        raise HTTPException(400, "Only finished, billable time entries can be invoiced")
    if any(e.invoice_id is not None for e in time_entries + expenses):
        raise HTTPException(400, "Selected sources already belong to an invoice")
    if any(e.currency != project.currency for e in expenses):
        raise HTTPException(400, "Selected expense currency must match project currency")

    # Build invoice line items
    line_items = []
    total = 0.0

    for entry in time_entries:
        amount = entry.amount or 0.0
        line_items.append({
            "description": f"{entry.description or 'Time'} ({entry.hours:.2f}h @ {entry.hourly_rate}/hr)",
            "quantity": entry.hours,
            "price": entry.hourly_rate,
            "amount": amount,
        })
        total += amount

    for exp in expenses:
        amt = float(getattr(exp, "amount", 0) or 0)
        line_items.append({
            "description": f"Expense: {getattr(exp, 'vendor', '') or ''} - {getattr(exp, 'category', '')}",
            "quantity": 1,
            "price": amt,
            "amount": amt,
        })
        total += amt

    if not line_items:
        raise HTTPException(status_code=400, detail="No valid items found to invoice")

    # The organization's invoice numbering (it also takes the lock that keeps two invoices
    # created at the same moment from taking the same number).
    invoice_number = generate_invoice_number(db)

    now = datetime.now(timezone.utc)
    due_date_str = payload.due_date or now.strftime("%Y-%m-%d")
    due_date = datetime.strptime(due_date_str, "%Y-%m-%d") if isinstance(due_date_str, str) else due_date_str

    invoice = Invoice(
        number=invoice_number,
        client_id=project.client_id,
        due_date=due_date,
        amount=round(total, 2),
        subtotal=round(total, 2),
        currency=project.currency,
        status="pending",
        notes=payload.notes or f"Generated from project: {project.name}",
        created_at=now,
        updated_at=now,
        created_by_user_id=current_user.id
    )
    try:
        db.add(invoice)
        db.flush()  # get invoice.id

        # Keep line IDs paired with their source, without changing legacy pricing.
        invoice_items = []
        for item in line_items:
            line = InvoiceItem(
                invoice_id=invoice.id, description=item["description"],
                quantity=item["quantity"], price=item["price"], amount=item["amount"],
            )
            db.add(line)
            invoice_items.append(line)
        db.flush()

        # Mark time entries as invoiced
        for entry in time_entries:
            entry.invoiced = True
            entry.invoice_id = invoice.id
            entry.invoice_number = invoice_number
            entry.status = "invoiced"
            entry.updated_at = now

        for exp in expenses:
            exp.invoiced = True
            exp.invoice_id = invoice.id

        sources = [ProjectInvoiceSource(
            invoice_item_id=line.id, project_id=project_id, time_entry_id=entry.id,
        ) for line, entry in zip(invoice_items[:len(time_entries)], time_entries)]
        sources.extend(ProjectInvoiceSource(
            invoice_item_id=line.id, project_id=project_id, expense_id=exp.id,
        ) for line, exp in zip(invoice_items[len(time_entries):], expenses))
        record_project_invoice_sources(db, project_id, sources)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(invoice)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="CREATE",
        resource_type="invoice",
        resource_id=str(invoice.id),
        resource_name=f"Invoice {invoice.number}",
        details={
            "project_id": project.id,
            "amount": invoice.amount,
            "currency": invoice.currency,
            "due_date": due_date_str,
            "line_items_count": len(line_items)
        },
        status="success"
    )

    return ProjectInvoiceResponse(
        invoice_id=invoice.id,
        invoice_number=invoice.number,
        amount=invoice.amount,
        currency=invoice.currency,
    )


# ---------------------------------------------------------------------------
# Task sub-routes (nested under projects)
# ---------------------------------------------------------------------------

@projects_router.post("/{project_id}/tasks", response_model=ProjectTaskResponse, status_code=201)
def create_task(
    project_id: int,
    payload: ProjectTaskCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "create tasks")
    _guard_rates(current_user, {"hourly_rate": payload.hourly_rate})
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    task = ProjectTask(
        project_id=project_id,
        name=payload.name,
        description=payload.description,
        estimated_hours=payload.estimated_hours,
        hourly_rate=payload.hourly_rate,
        status=payload.status,
        kanban_status=payload.kanban_status,
        kanban_position=payload.kanban_position or _next_task_position(project_id, payload.kanban_status, db),
        priority=payload.priority,
        due_date=payload.due_date,
        custom_fields=payload.custom_fields or {},
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="CREATE",
        resource_type="project_task",
        resource_id=str(task.id),
        resource_name=task.name,
        details=payload.model_dump(),
        status="success"
    )

    # Inject the computed field directly on the ORM object.
    # Spreading task.__dict__ after db.refresh() only contains _sa_instance_state
    # (all column attrs are expired), causing a Pydantic ResponseValidationError.
    # With from_attributes=True, Pydantic reads real column values on demand.
    task.actual_hours = 0.0
    return task


@projects_router.get("/{project_id}/tasks", response_model=List[ProjectTaskResponse])
def list_tasks(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    tasks = (
        db.query(ProjectTask)
        .filter(ProjectTask.project_id == project_id)
        .order_by(ProjectTask.kanban_status.asc(), ProjectTask.kanban_position.asc(), ProjectTask.id.asc())
        .all()
    )
    return [_task_with_actual_hours(task, db) for task in tasks]


@projects_router.get("/{project_id}/kanban", response_model=ProjectKanbanResponse)
def get_project_kanban(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    columns = _ensure_default_kanban_columns(project_id, db)
    tasks = (
        db.query(ProjectTask)
        .filter(ProjectTask.project_id == project_id)
        .order_by(ProjectTask.kanban_status.asc(), ProjectTask.kanban_position.asc(), ProjectTask.id.asc())
        .all()
    )
    custom_fields = (
        db.query(ProjectCustomField)
        .filter(ProjectCustomField.project_id == project_id)
        .order_by(ProjectCustomField.position.asc(), ProjectCustomField.id.asc())
        .all()
    )
    return {
        "project": _enrich_project(project, db),
        "columns": columns,
        "tasks": [_task_with_actual_hours(task, db) for task in tasks],
        "custom_fields": custom_fields,
    }


@projects_router.patch("/{project_id}/kanban/columns", response_model=List[KanbanColumnResponse])
def update_kanban_columns(
    project_id: int,
    payload: List[KanbanColumnUpdate],
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change the board")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    existing = {
        column.key: column
        for column in db.query(ProjectKanbanColumn).filter(ProjectKanbanColumn.project_id == project_id).all()
    }
    seen_keys = set()
    now = datetime.now(timezone.utc)
    for item in payload:
        if item.key in seen_keys:
            raise HTTPException(status_code=400, detail=f"Duplicate Kanban column key: {item.key}")
        seen_keys.add(item.key)
        column = existing.get(item.key)
        if not column:
            column = ProjectKanbanColumn(project_id=project_id, key=item.key, created_at=now)
            db.add(column)
        column.name = item.name
        column.position = item.position
        column.hidden = item.hidden
        column.updated_at = now

    db.commit()
    return (
        db.query(ProjectKanbanColumn)
        .filter(ProjectKanbanColumn.project_id == project_id)
        .order_by(ProjectKanbanColumn.position.asc(), ProjectKanbanColumn.id.asc())
        .all()
    )


@projects_router.post("/{project_id}/kanban/reorder", response_model=List[ProjectTaskResponse])
def reorder_kanban_tasks(
    project_id: int,
    payload: KanbanReorderRequest,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change the board")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    task_ids = [item.task_id for item in payload.tasks]
    if len(task_ids) != len(set(task_ids)):
        raise HTTPException(status_code=400, detail="Duplicate task IDs in reorder request")

    tasks = db.query(ProjectTask).filter(ProjectTask.id.in_(task_ids)).all() if task_ids else []
    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(task_ids) or any(task.project_id != project_id for task in tasks):
        raise HTTPException(status_code=400, detail="All reordered tasks must belong to the project")

    valid_column_keys = {
        column.key for column in _ensure_default_kanban_columns(project_id, db) if not column.hidden
    }
    now = datetime.now(timezone.utc)
    for item in payload.tasks:
        if item.kanban_status not in valid_column_keys:
            raise HTTPException(status_code=400, detail=f"Unknown Kanban column: {item.kanban_status}")
        task = by_id[item.task_id]
        task.kanban_status = item.kanban_status
        task.kanban_position = item.kanban_position
        task.status = "completed" if item.kanban_status == "done" else "active"
        task.updated_at = now

    db.commit()
    updated = (
        db.query(ProjectTask)
        .filter(ProjectTask.project_id == project_id)
        .order_by(ProjectTask.kanban_status.asc(), ProjectTask.kanban_position.asc(), ProjectTask.id.asc())
        .all()
    )
    return [_task_with_actual_hours(task, db) for task in updated]


@projects_router.post("/{project_id}/custom-fields", response_model=ProjectCustomFieldResponse, status_code=201)
def create_custom_field(
    project_id: int,
    payload: ProjectCustomFieldCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change custom fields")
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    duplicate = (
        db.query(ProjectCustomField)
        .filter(ProjectCustomField.project_id == project_id, ProjectCustomField.key == payload.key)
        .first()
    )
    if duplicate:
        raise HTTPException(status_code=409, detail="A custom field with this key already exists")

    now = datetime.now(timezone.utc)
    field = ProjectCustomField(project_id=project_id, created_at=now, updated_at=now, **payload.model_dump())
    db.add(field)
    db.commit()
    db.refresh(field)
    return field


@projects_router.get("/{project_id}/custom-fields", response_model=List[ProjectCustomFieldResponse])
def list_custom_fields(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    return (
        db.query(ProjectCustomField)
        .filter(ProjectCustomField.project_id == project_id)
        .order_by(ProjectCustomField.position.asc(), ProjectCustomField.id.asc())
        .all()
    )


@projects_router.patch("/{project_id}/custom-fields/{field_id}", response_model=ProjectCustomFieldResponse)
def update_custom_field(
    project_id: int,
    field_id: int,
    payload: ProjectCustomFieldUpdate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change custom fields")
    field = (
        db.query(ProjectCustomField)
        .filter(ProjectCustomField.id == field_id, ProjectCustomField.project_id == project_id)
        .first()
    )
    if not field:
        raise HTTPException(status_code=404, detail="Custom field not found")

    updates = payload.model_dump(exclude_unset=True)
    if "key" in updates:
        duplicate = (
            db.query(ProjectCustomField)
            .filter(
                ProjectCustomField.project_id == project_id,
                ProjectCustomField.key == updates["key"],
                ProjectCustomField.id != field_id,
            )
            .first()
        )
        if duplicate:
            raise HTTPException(status_code=409, detail="A custom field with this key already exists")
    for name, value in updates.items():
        setattr(field, name, value)
    field.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(field)
    return field


@projects_router.delete("/{project_id}/custom-fields/{field_id}", status_code=204)
def delete_custom_field(
    project_id: int,
    field_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change custom fields")
    field = (
        db.query(ProjectCustomField)
        .filter(ProjectCustomField.id == field_id, ProjectCustomField.project_id == project_id)
        .first()
    )
    if not field:
        raise HTTPException(status_code=404, detail="Custom field not found")
    db.delete(field)
    db.commit()


@projects_router.patch("/{project_id}/tasks/{task_id}", response_model=ProjectTaskResponse)
def update_task(
    project_id: int,
    task_id: int,
    payload: ProjectTaskUpdate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change tasks")
    task = db.query(ProjectTask).filter(
        ProjectTask.id == task_id,
        ProjectTask.project_id == project_id,
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    updates = payload.model_dump(exclude_unset=True)
    _guard_rates(current_user, updates, task)
    if updates.get("status") == "completed" and "kanban_status" not in updates:
        updates["kanban_status"] = "done"
    elif updates.get("status") == "active" and task.kanban_status == "done" and "kanban_status" not in updates:
        updates["kanban_status"] = "todo"

    for field, value in updates.items():
        setattr(task, field, value)
    task.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(task)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="UPDATE",
        resource_type="project_task",
        resource_id=str(task.id),
        resource_name=task.name,
        details=updates,
        status="success"
    )

    actual_minutes = (
        db.query(func.sum(TimeEntry.duration_minutes))
        .filter(TimeEntry.task_id == task_id, TimeEntry.status != "in_progress")
        .scalar()
    ) or 0
    task.actual_hours = round(actual_minutes / 60.0, 2)
    return task


@projects_router.delete("/{project_id}/tasks/{task_id}", status_code=204)
def delete_task(
    project_id: int,
    task_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "delete tasks")
    task = db.query(ProjectTask).filter(
        ProjectTask.id == task_id,
        ProjectTask.project_id == project_id,
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    db.delete(task)
    db.commit()

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="DELETE",
        resource_type="project_task",
        resource_id=str(task_id),
        resource_name=task.name,
        status="success"
    )


# ---------------------------------------------------------------------------
# Time Entries Router
# ---------------------------------------------------------------------------

time_entries_router = APIRouter()


# ---- IMPORTANT: static paths first, THEN /{entry_id} ----

@time_entries_router.post("/timer/start", response_model=TimeEntryResponse, status_code=201)
def timer_start(
    payload: TimerStartRequest,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Start the live timer. Only one active timer per user is allowed."""
    require_non_viewer(current_user, "track time")
    try:  # two simultaneous starts must not both pass the check below
        lock_until_commit(db, 7710301, f"timer:{current_user.id}")
    except LockTimeout:
        raise HTTPException(status_code=503, detail="Please try again")
    # Check for an already-running timer
    existing = (
        db.query(TimeEntry)
        .filter(TimeEntry.user_id == current_user.id, TimeEntry.status == "in_progress")
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="A timer is already running. Stop it first.")

    project = db.query(Project).filter(Project.id == payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    task = (
        db.query(ProjectTask)
        .filter(ProjectTask.id == payload.task_id, ProjectTask.project_id == payload.project_id)
        .first()
        if payload.task_id else None
    )
    if payload.task_id and not task:
        raise HTTPException(status_code=404, detail="Task not found for this project")
    now = datetime.now(timezone.utc)
    started = payload.started_at or now
    hourly_rate = _entry_rate(payload.hourly_rate, task, project, current_user)

    entry = TimeEntry(
        project_id=payload.project_id,
        task_id=payload.task_id,
        user_id=current_user.id,
        client_id=project.client_id,
        description=payload.description,
        hourly_rate=hourly_rate,
        billable=payload.billable,
        started_at=started,
        ended_at=None,
        status="in_progress",
        invoiced=False,
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(entry)
        db.flush()
        snapshot_entry_cost(db, entry)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(entry)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="START",
        resource_type="timer",
        resource_id=str(entry.id),
        resource_name=f"Timer for Project {payload.project_id}",
        details=payload.model_dump(),
        status="success"
    )

    return _enrich_time_entry(entry, db)


@time_entries_router.post("/timer/stop", response_model=TimeEntryResponse)
def timer_stop(
    payload: TimerStopRequest,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Stop the active timer, compute duration and amount."""
    require_non_viewer(current_user, "track time")
    entry = (
        db.query(TimeEntry)
        .filter(TimeEntry.user_id == current_user.id, TimeEntry.status == "in_progress")
        .first()
    )
    if not entry:
        raise HTTPException(status_code=404, detail="No active timer found")

    now = datetime.now(timezone.utc)
    ended = payload.ended_at or now
    started = entry.started_at if entry.started_at.tzinfo else entry.started_at.replace(tzinfo=timezone.utc)
    if ended < started:
        raise HTTPException(status_code=400, detail="The end time is before the start time")

    # Compute duration
    delta = ended - started
    entry.ended_at = ended
    entry.duration_minutes = max(1, int(delta.total_seconds() / 60))
    entry.notes = payload.notes
    entry.status = "logged"
    entry.updated_at = now
    entry.compute_amount()

    db.commit()
    db.refresh(entry)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="STOP",
        resource_type="timer",
        resource_id=str(entry.id),
        resource_name=f"Timer for Project {entry.project_id}",
        details={
            "duration_minutes": entry.duration_minutes,
            "amount": entry.amount,
            "notes": entry.notes
        },
        status="success"
    )

    return _enrich_time_entry(entry, db)


@time_entries_router.get("/timer/active", response_model=TimerActiveResponse)
def timer_active(
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Return the currently active timer for the current user (if any)."""
    entry = (
        db.query(TimeEntry)
        .filter(TimeEntry.user_id == current_user.id, TimeEntry.status == "in_progress")
        .order_by(TimeEntry.started_at.desc())
        .first()
    )
    if not entry:
        return TimerActiveResponse(active=False, entry=None, elapsed_seconds=None)

    now = datetime.now(timezone.utc)
    started = entry.started_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    elapsed = int((now - started).total_seconds())

    enriched = _enrich_time_entry(entry, db)
    return TimerActiveResponse(
        active=True,
        entry=TimeEntryResponse(**enriched),
        elapsed_seconds=elapsed,
    )


@time_entries_router.get("/export/monthly")
def export_monthly(
    year: int = Query(...),
    month: int = Query(..., ge=1, le=12),
    project_id: Optional[int] = Query(None),
    client_id: Optional[int] = Query(None),
    user_id: Optional[int] = Query(None),
    billable_only: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Export a monthly time report as a CSV file for active projects only.
    """
    require_non_viewer(current_user, "export time")
    from calendar import monthrange

    _, last_day = monthrange(year, month)
    start_dt = datetime(year, month, 1, tzinfo=timezone.utc)
    end_dt = datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc)

    q = (
        db.query(TimeEntry)
        .join(Project, Project.id == TimeEntry.project_id)
        .filter(
            TimeEntry.started_at >= start_dt,
            TimeEntry.started_at <= end_dt,
            TimeEntry.status != "in_progress",
            Project.status == "active",
        )
    )
    if project_id:
        q = q.filter(TimeEntry.project_id == project_id)
    if client_id:
        q = q.filter(TimeEntry.client_id == client_id)
    q = _scope_entries(q, current_user)
    if user_id:
        q = q.filter(TimeEntry.user_id == user_id)
    if billable_only:
        q = q.filter(TimeEntry.billable.is_(True))

    entries = q.order_by(TimeEntry.started_at.asc()).all()

    headers = [
        "Date", "Client Name", "Project", "Task",
        "Description", "Notes", "Hours",
        "Billable", "Status", "Invoiced", "Invoice #"
    ]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for entry in entries:
        project = db.query(Project).filter(Project.id == entry.project_id).first()
        task = db.query(ProjectTask).filter(ProjectTask.id == entry.task_id).first() if entry.task_id else None
        client = db.query(Client).filter(Client.id == entry.client_id).first() if entry.client_id else None

        writer.writerow([_csv_cell(c) for c in [
            entry.started_at.strftime("%Y-%m-%d"),
            client.name if client else f"Client {entry.client_id}",
            project.name if project else f"Project {entry.project_id}",
            task.name if task else "",
            entry.description or "",
            entry.notes or "",
            round(entry.hours, 2),
            "Yes" if entry.billable else "No",
            entry.status,
            "Yes" if entry.invoiced else "No",
            entry.invoice_number or "",
        ]])

    filename = f"time_report_{year}_{month:02d}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@time_entries_router.post("/import/csv", response_model=TimeImportResponse, status_code=201)
async def import_time_entries_csv(
    file: UploadFile = File(...),
    use_ai: bool = Form(False),
    missing_project_strategy: str = Form("error"),
    fallback_project_name: Optional[str] = Form(None),
    fallback_project_id: Optional[int] = Form(None),
    task_name_column: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Import projects, optional tasks, and logged time entries from a CSV file.

    Recognized columns include client/client_name/client_id, project/project_name/project_id,
    task/task_name, date, start/end or started_at/ended_at, hours/duration_minutes,
    hourly_rate/rate, billable, description, notes, currency, and billing_method.
    If use_ai is true and an AI provider is configured, the model first normalizes
    unusual CSV headers into that canonical shape.
    """
    require_non_viewer(current_user, "import time")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a CSV file")

    if missing_project_strategy not in {"error", "existing_project", "single_project", "row_project"}:
        raise HTTPException(status_code=400, detail="Invalid missing project strategy")

    fallback_project: Optional[Project] = None
    if missing_project_strategy == "existing_project":
        if not fallback_project_id:
            raise HTTPException(status_code=400, detail="Choose an existing project for unrecognized rows")
        fallback_project = db.query(Project).filter(Project.id == fallback_project_id).first()
        if not fallback_project:
            raise HTTPException(status_code=404, detail="Fallback project not found")
        if fallback_project.status != "active":
            raise HTTPException(status_code=400, detail="Choose an active project for import")

    content = await file.read()
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="CSV import is limited to 2MB")

    try:
        csv_content = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded")

    ai_rows = _normalize_rows_with_ai(csv_content, db) if use_ai else None
    rows = ai_rows or _canonicalize_csv_rows(csv_content)
    rows = _apply_task_name_column_override(csv_content, rows, task_name_column)
    if not rows:
        raise HTTPException(status_code=400, detail="CSV file has no importable rows")

    result = TimeImportResponse(ai_used=bool(ai_rows))
    now = datetime.now(timezone.utc)
    created_project_ids: set[int] = set()
    reused_project_ids: set[int] = set()
    created_task_ids: set[int] = set()
    shared_missing_project: Optional[Project] = None
    imported_entries: list[TimeEntry] = []

    for index, row in enumerate(rows, start=2):
        try:
            started_at = _parse_datetime(row.get("started_at"))
            ended_at = _parse_datetime(row.get("ended_at"))
            if not started_at:
                date_dt = _parse_date(row.get("date"))
                start_time = _parse_time(row.get("start_time")) or time(0, 0)
                if date_dt:
                    started_at = datetime.combine(date_dt.date(), start_time, tzinfo=timezone.utc)
            if started_at and not ended_at:
                end_time = _parse_time(row.get("end_time"))
                if end_time:
                    ended_at = datetime.combine(started_at.date(), end_time, tzinfo=timezone.utc)
                    if ended_at < started_at:
                        ended_at += timedelta(days=1)

            duration_minutes = _parse_int(row.get("duration_minutes"))
            hours = _parse_float(row.get("hours"))
            if duration_minutes is None and hours is not None:
                duration_minutes = max(1, int(round(hours * 60)))
            if duration_minutes is None and started_at and ended_at:
                duration_minutes = max(1, int((ended_at - started_at).total_seconds() / 60))
            if not ended_at and started_at and duration_minutes:
                ended_at = started_at + timedelta(minutes=duration_minutes)

            if not started_at:
                raise ValueError("A date/start time or started_at value is required")
            if duration_minutes is None:
                raise ValueError("Duration is required as hours, duration_minutes, or end time")

            project_id = _parse_int(row.get("project_id"))
            project_name = str(row.get("project_name") or "").strip()
            if missing_project_strategy == "existing_project":
                if not fallback_project:
                    raise ValueError("Fallback project not found")
                project = fallback_project
                client_id = project.client_id
                reused_project_ids.add(project.id)
            elif missing_project_strategy == "single_project":
                if shared_missing_project:
                    project = shared_missing_project
                    client_id = project.client_id
                    reused_project_ids.add(project.id)
                else:
                    client_id = _client_id_for_import_row(db, row, current_user, now, result)
                    fallback_name = str(fallback_project_name or "").strip() or _project_name_from_import_file(file.filename)
                    project = _get_or_create_import_project(
                        db=db,
                        project_name=fallback_name,
                        client_id=client_id,
                        row=row,
                        current_user=current_user,
                        now=now,
                        created_project_ids=created_project_ids,
                        reused_project_ids=reused_project_ids,
                        reuse_existing=False,
                    )
                    shared_missing_project = project
            elif missing_project_strategy == "row_project":
                client_id = _client_id_for_import_row(db, row, current_user, now, result)
                fallback_name = _project_name_from_import_row(row, index)
                project = _get_or_create_import_project(
                    db=db,
                    project_name=fallback_name,
                    client_id=client_id,
                    row=row,
                    current_user=current_user,
                    now=now,
                    created_project_ids=created_project_ids,
                    reused_project_ids=reused_project_ids,
                    reuse_existing=False,
                )
            elif project_id:
                project = db.query(Project).filter(Project.id == project_id).first()
                if not project:
                    raise ValueError(f"Project #{project_id} was not found")
                client_id = project.client_id
                reused_project_ids.add(project.id)
            elif project_name:
                client_id = _parse_int(row.get("client_id"))
                client_name = str(row.get("client_name") or "").strip()
                project = None
                if client_id:
                    client = db.query(Client).filter(Client.id == client_id).first()
                    if not client:
                        raise ValueError(f"Client #{client_id} was not found")
                elif client_name:
                    client = _find_client_by_name(db, client_name)
                    if not client:
                        client = Client(
                            name=client_name,
                            preferred_currency=(str(row.get("currency") or "USD").strip().upper()[:3] or "USD"),
                            source="time_import",
                            owner_user_id=current_user.id,
                            created_at=now,
                            updated_at=now,
                        )
                        db.add(client)
                        db.flush()
                        result.created_clients += 1
                    client_id = client.id
                else:
                    project = _find_project_by_name(db, project_name, statuses={"active"})
                    if project:
                        client_id = project.client_id
                        reused_project_ids.add(project.id)
                    else:
                        currency = str(row.get("currency") or "USD").strip().upper()[:3] or "USD"
                        client, created_import_client = _get_or_create_import_client(db, current_user, now, currency)
                        if created_import_client:
                            result.created_clients += 1
                        client_id = client.id

                project = project or _find_project(db, project_name, client_id, statuses={"active"})
                if project:
                    reused_project_ids.add(project.id)
                else:
                    currency = str(row.get("currency") or "USD").strip().upper()[:3] or "USD"
                    project_hourly_rate = _import_rate(row.get("hourly_rate"), current_user)
                    project = Project(
                        client_id=client_id,
                        name=project_name,
                        billing_method=str(row.get("billing_method") or "hourly").strip() or "hourly",
                        hourly_rate=project_hourly_rate,
                        status="active",
                        currency=currency,
                        created_by=current_user.id,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(project)
                    db.flush()
                    created_project_ids.add(project.id)
            else:
                raise ValueError("Project name or project_id is required")

            task_id = None
            task = None
            task_name = str(row.get("task_name") or "").strip()
            if task_name:
                task = _find_task(db, project.id, task_name)
                if not task:
                    task = ProjectTask(
                        project_id=project.id,
                        name=task_name,
                        hourly_rate=_import_rate(row.get("hourly_rate"), current_user),
                        status="active",
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(task)
                    db.flush()
                    created_task_ids.add(task.id)
                task_id = task.id

            hourly_rate = _entry_rate(_parse_rate(row.get("hourly_rate")), task, project, current_user)  # only an admin's value counts
            entry = TimeEntry(
                project_id=project.id,
                task_id=task_id,
                user_id=current_user.id,
                client_id=client_id,
                description=(str(row.get("description")).strip() if row.get("description") else None),
                notes=(str(row.get("notes")).strip() if row.get("notes") else None),
                started_at=started_at,
                ended_at=ended_at,
                duration_minutes=duration_minutes,
                hourly_rate=hourly_rate,
                billable=_parse_bool(row.get("billable"), default=True),
                status="logged",
                invoiced=False,
                created_at=now,
                updated_at=now,
            )
            entry.compute_amount()
            db.add(entry)
            imported_entries.append(entry)
            result.created_time_entries += 1
        except Exception as exc:
            result.skipped_rows += 1
            result.errors.append(TimeImportError(row=index, message=str(exc)))

    if result.created_time_entries == 0:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail={"message": "No time entries could be imported", "errors": [e.model_dump() for e in result.errors]},
        )

    try:
        db.flush()
        for entry in imported_entries:
            snapshot_entry_cost(db, entry)
        db.commit()
    except Exception:
        db.rollback()
        raise
    result.created_projects = len(created_project_ids)
    result.reused_projects = len(reused_project_ids - created_project_ids)
    result.created_tasks = len(created_task_ids)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="IMPORT",
        resource_type="time_entries",
        resource_id=file.filename,
        resource_name=f"Time CSV import: {file.filename}",
        details=result.model_dump(),
        status="success" if result.skipped_rows == 0 else "partial_success",
    )

    return result


# ---- Standard CRUD (AFTER static paths) ----

@time_entries_router.post("", response_model=TimeEntryResponse, status_code=201)
def create_time_entry(
    payload: TimeEntryCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Manually log a time entry (not a timer start)."""
    require_non_viewer(current_user, "log time")
    project = db.query(Project).filter(Project.id == payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    now = datetime.now(timezone.utc)
    task = (
        db.query(ProjectTask)
        .filter(ProjectTask.id == payload.task_id, ProjectTask.project_id == payload.project_id)
        .first()
        if payload.task_id else None
    )
    if payload.task_id and not task:
        raise HTTPException(status_code=404, detail="Task not found for this project")
    hourly_rate = _entry_rate(payload.hourly_rate, task, project, current_user)

    # Compute duration if ended_at is provided and duration_minutes is not
    duration_minutes = payload.duration_minutes
    ended_at = payload.ended_at
    if ended_at and duration_minutes is None:
        delta = ended_at - payload.started_at
        duration_minutes = max(1, int(delta.total_seconds() / 60))

    entry = TimeEntry(
        project_id=payload.project_id,
        task_id=payload.task_id,
        user_id=current_user.id,
        client_id=project.client_id,
        description=payload.description,
        notes=payload.notes,
        started_at=payload.started_at,
        ended_at=ended_at,
        duration_minutes=duration_minutes,
        hourly_rate=hourly_rate,
        billable=payload.billable,
        status="logged",
        invoiced=False,
        created_at=now,
        updated_at=now,
    )
    entry.compute_amount()
    try:
        db.add(entry)
        db.flush()
        snapshot_entry_cost(db, entry)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(entry)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="CREATE",
        resource_type="time_entry",
        resource_id=str(entry.id),
        resource_name=f"Time Log for Project {payload.project_id}",
        details=payload.model_dump(),
        status="success"
    )

    return _enrich_time_entry(entry, db)


@time_entries_router.get("", response_model=List[TimeEntryResponse])
def list_time_entries(
    project_id: Optional[int] = Query(None),
    task_id: Optional[int] = Query(None),
    user_id: Optional[int] = Query(None),
    client_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    invoiced: Optional[bool] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    q = _scope_entries(db.query(TimeEntry), current_user)
    if project_id:
        q = q.filter(TimeEntry.project_id == project_id)
    if task_id:
        q = q.filter(TimeEntry.task_id == task_id)
    if user_id:
        q = q.filter(TimeEntry.user_id == user_id)
    if client_id:
        q = q.filter(TimeEntry.client_id == client_id)
    if status:
        q = q.filter(TimeEntry.status == status)
    if invoiced is not None:
        q = q.filter(TimeEntry.invoiced == invoiced)
    entries = q.order_by(TimeEntry.started_at.desc()).offset(skip).limit(limit).all()
    return [_enrich_time_entry(e, db) for e in entries]


@time_entries_router.patch("/{entry_id}", response_model=TimeEntryResponse)
def update_time_entry(
    entry_id: int,
    payload: TimeEntryUpdate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "change time entries")
    entry = _entry_or_404(db, entry_id, current_user)
    _refuse_if_invoiced(entry)

    updates = payload.model_dump(exclude_unset=True)
    if "status" in updates and entry.status == "in_progress":
        raise HTTPException(status_code=400, detail="Stop the timer to finish this entry")
    # The edit form sends the rate with every save, so a member's value is simply not used
    # (it is not an error); only an admin's value changes what the entry is billed at.
    if "hourly_rate" in updates and not _sees_all_entries(current_user):
        updates.pop("hourly_rate")
    task = None
    if "task_id" in updates and updates["task_id"] is not None:
        task = (
            db.query(ProjectTask)
            .filter(ProjectTask.id == updates["task_id"], ProjectTask.project_id == entry.project_id)
            .first()
        )
        if not task:
            raise HTTPException(status_code=404, detail="Task not found for this project")
    if "task_id" in updates and updates["task_id"] != entry.task_id and "hourly_rate" not in updates:
        # Moving an entry to another task bills it at that task's rate (else the project's).
        project = db.query(Project).filter(Project.id == entry.project_id).first()
        updates["hourly_rate"] = _resolve_hourly_rate(None, task, project) if project else entry.hourly_rate

    for field, value in updates.items():
        setattr(entry, field, value)

    # Recompute duration from started_at/ended_at if both are set and duration_minutes not explicit
    if entry.started_at and entry.ended_at and "duration_minutes" not in updates:
        started = entry.started_at if entry.started_at.tzinfo else entry.started_at.replace(tzinfo=timezone.utc)
        ended = entry.ended_at if entry.ended_at.tzinfo else entry.ended_at.replace(tzinfo=timezone.utc)
        if ended < started:
            db.rollback()
            raise HTTPException(status_code=400, detail="The end time is before the start time")
        entry.duration_minutes = max(1, int((ended - started).total_seconds() / 60))

    entry.compute_amount()
    entry.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(entry)

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="UPDATE",
        resource_type="time_entry",
        resource_id=str(entry.id),
        resource_name=f"Time Log for Project {entry.project_id}",
        details=payload.model_dump(exclude_unset=True),
        status="success"
    )

    return _enrich_time_entry(entry, db)


@time_entries_router.delete("/{entry_id}", status_code=204)
def delete_time_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_non_viewer(current_user, "delete time entries")
    entry = _entry_or_404(db, entry_id, current_user)
    _refuse_if_invoiced(entry)
    db.delete(entry)
    db.commit()

    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="DELETE",
        resource_type="time_entry",
        resource_id=str(entry_id),
        resource_name=f"Time Log for Project {entry.project_id}",
        status="success"
    )
