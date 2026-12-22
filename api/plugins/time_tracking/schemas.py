"""
Time Tracking Plugin — Pydantic Schemas

Covers:
  - Project CRUD schemas
  - ProjectTask CRUD schemas
  - TimeEntry CRUD schemas (with computed `hours` field)
  - Timer request/response schemas
  - Project summary and unbilled items schemas
  - Monthly export filter / row schemas
"""

from __future__ import annotations
from typing import Any, Dict, Literal, Optional, List
from datetime import date, datetime, timezone
from pydantic import BaseModel, Field, field_validator, model_validator

# Limits for values a caller sends.  They are applied to request models only: response
# models also carry values that were saved before these limits existed.
MAX_HOURLY_RATE = 100_000.0
MAX_MONEY = 1_000_000_000.0
MAX_HOURS = 1_000_000.0
MAX_ENTRY_MINUTES = 60 * 24 * 31          # one entry never spans more than a month
# Statuses a person may set on a finished entry; "in_progress" belongs to the timer and
# "invoiced" to invoicing.
EDITABLE_ENTRY_STATUSES = ("logged", "approved")


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """A datetime without a zone is read as UTC, so it can be compared with the others."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# ---------------------------------------------------------------------------
# Project schemas
# ---------------------------------------------------------------------------

class ProjectBase(BaseModel):
    client_id: int
    name: str
    description: Optional[str] = None
    billing_method: str = "hourly"   # 'hourly' | 'fixed_cost'
    hourly_rate: Optional[float] = None
    fixed_amount: Optional[float] = None
    budget_hours: Optional[float] = None
    budget_amount: Optional[float] = None
    status: str = "active"
    currency: str = "USD"


class ProjectCreate(ProjectBase):
    hourly_rate: Optional[float] = Field(None, ge=0, le=MAX_HOURLY_RATE)
    fixed_amount: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    budget_hours: Optional[float] = Field(None, ge=0, le=MAX_HOURS)
    budget_amount: Optional[float] = Field(None, ge=0, le=MAX_MONEY)

    pass


class ProjectUpdate(BaseModel):
    client_id: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    billing_method: Optional[str] = None
    hourly_rate: Optional[float] = Field(None, ge=0, le=MAX_HOURLY_RATE)
    fixed_amount: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    budget_hours: Optional[float] = Field(None, ge=0, le=MAX_HOURS)
    budget_amount: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    status: Optional[str] = None
    currency: Optional[str] = None


class ProjectResponse(ProjectBase):
    id: int
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    # Enriched fields (joined in the router)
    client_name: Optional[str] = None
    total_hours_logged: Optional[float] = None
    total_amount_logged: Optional[float] = None

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# ProjectTask schemas
# ---------------------------------------------------------------------------

class ProjectTaskBase(BaseModel):
    name: str
    description: Optional[str] = None
    estimated_hours: Optional[float] = None
    hourly_rate: Optional[float] = None
    status: str = "active"
    kanban_status: str = "todo"
    kanban_position: int = 0
    priority: Optional[str] = None
    due_date: Optional[date] = None
    custom_fields: Dict[str, Any] = Field(default_factory=dict)


class ProjectTaskCreate(ProjectTaskBase):
    project_id: int
    estimated_hours: Optional[float] = Field(None, ge=0, le=MAX_HOURS)
    hourly_rate: Optional[float] = Field(None, ge=0, le=MAX_HOURLY_RATE)


class ProjectTaskUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    estimated_hours: Optional[float] = Field(None, ge=0, le=MAX_HOURS)
    hourly_rate: Optional[float] = Field(None, ge=0, le=MAX_HOURLY_RATE)
    status: Optional[str] = None
    kanban_status: Optional[str] = None
    kanban_position: Optional[int] = None
    priority: Optional[str] = None
    due_date: Optional[date] = None
    custom_fields: Optional[Dict[str, Any]] = None


class ProjectTaskResponse(ProjectTaskBase):
    id: int
    project_id: int
    created_at: datetime
    updated_at: datetime

    # Enriched
    actual_hours: Optional[float] = None

    model_config = {"from_attributes": True}


class KanbanColumnBase(BaseModel):
    key: str
    name: str
    position: int = 0
    hidden: bool = False


class KanbanColumnUpdate(BaseModel):
    id: Optional[int] = None
    key: str
    name: str
    position: int = 0
    hidden: bool = False


class KanbanColumnResponse(KanbanColumnBase):
    id: int
    project_id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProjectCustomFieldBase(BaseModel):
    key: str
    name: str
    field_type: str = "text"
    options: List[str] = Field(default_factory=list)
    required: bool = False
    position: int = 0


class ProjectCustomFieldCreate(ProjectCustomFieldBase):
    pass


class ProjectCustomFieldUpdate(BaseModel):
    key: Optional[str] = None
    name: Optional[str] = None
    field_type: Optional[str] = None
    options: Optional[List[str]] = None
    required: Optional[bool] = None
    position: Optional[int] = None


class ProjectCustomFieldResponse(ProjectCustomFieldBase):
    id: int
    project_id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class KanbanTaskMove(BaseModel):
    task_id: int
    kanban_status: str
    kanban_position: int


class KanbanReorderRequest(BaseModel):
    tasks: List[KanbanTaskMove]


class ProjectKanbanResponse(BaseModel):
    project: ProjectResponse
    columns: List[KanbanColumnResponse]
    tasks: List[ProjectTaskResponse]
    custom_fields: List[ProjectCustomFieldResponse]


# ---------------------------------------------------------------------------
# TimeEntry schemas
# ---------------------------------------------------------------------------

class TimeEntryBase(BaseModel):
    project_id: int
    task_id: Optional[int] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    hourly_rate: float
    billable: bool = True


class TimeEntryCreate(TimeEntryBase):
    """
    For manual log: provide started_at + ended_at OR started_at + duration_minutes.
    For timer start: provide only started_at (ended_at is None, status='in_progress').
    """
    # Only an admin's value is used; everyone else gets the task or project rate.
    hourly_rate: float = Field(0.0, ge=0, le=MAX_HOURLY_RATE)
    started_at: datetime
    ended_at: Optional[datetime] = None
    duration_minutes: Optional[int] = Field(None, ge=0, le=MAX_ENTRY_MINUTES)

    _utc = field_validator("started_at", "ended_at")(_as_utc)

    @model_validator(mode="after")
    def _end_not_before_start(self):
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        return self


class TimeEntryUpdate(BaseModel):
    task_id: Optional[int] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    duration_minutes: Optional[int] = Field(None, ge=0, le=MAX_ENTRY_MINUTES)
    hourly_rate: Optional[float] = Field(None, ge=0, le=MAX_HOURLY_RATE)
    billable: Optional[bool] = None
    status: Optional[Literal["logged", "approved"]] = None

    _utc = field_validator("started_at", "ended_at")(_as_utc)


class TimeEntryResponse(TimeEntryBase):
    id: int
    user_id: int
    client_id: int
    started_at: datetime
    ended_at: Optional[datetime] = None
    duration_minutes: Optional[int] = None
    amount: Optional[float] = None
    status: str
    invoiced: bool
    invoice_id: Optional[int] = None
    invoice_number: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    # Computed
    hours: float = 0.0

    # Enriched
    project_name: Optional[str] = None
    task_name: Optional[str] = None
    client_name: Optional[str] = None

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def compute_hours(self) -> "TimeEntryResponse":
        if self.duration_minutes is not None:
            self.hours = round(self.duration_minutes / 60.0, 4)
        return self


# ---------------------------------------------------------------------------
# Timer schemas
# ---------------------------------------------------------------------------

class TimerStartRequest(BaseModel):
    project_id: int
    task_id: Optional[int] = None
    description: Optional[str] = None
    # Only an admin's value is used; everyone else gets the task or project rate.
    hourly_rate: float = Field(0.0, ge=0, le=MAX_HOURLY_RATE)
    billable: bool = True
    started_at: Optional[datetime] = None  # defaults to now() if omitted

    _utc = field_validator("started_at")(_as_utc)


class TimerStopRequest(BaseModel):
    notes: Optional[str] = None
    ended_at: Optional[datetime] = None  # defaults to now() if omitted

    _utc = field_validator("ended_at")(_as_utc)


class TimerActiveResponse(BaseModel):
    """Returns the currently running timer, or null if none."""
    active: bool
    entry: Optional[TimeEntryResponse] = None
    elapsed_seconds: Optional[int] = None  # server-computed seconds since started_at


# ---------------------------------------------------------------------------
# Project summary & unbilled
# ---------------------------------------------------------------------------

class ProjectSummaryResponse(BaseModel):
    project_id: int
    project_name: str
    client_id: int
    client_name: Optional[str] = None
    status: str
    billing_method: str
    budget_hours: Optional[float] = None
    budget_amount: Optional[float] = None
    total_hours_logged: float = 0.0
    total_amount_logged: float = 0.0
    total_expenses: float = 0.0
    unbilled_hours: float = 0.0
    unbilled_amount: float = 0.0
    hours_used_pct: Optional[float] = None
    budget_used_pct: Optional[float] = None


class UnbilledTimeEntry(BaseModel):
    id: int
    task_name: Optional[str] = None
    description: Optional[str] = None
    started_at: datetime
    hours: float
    hourly_rate: float
    amount: float
    billable: bool

    model_config = {"from_attributes": True}


class UnbilledExpense(BaseModel):
    id: int
    category: Optional[str] = None
    vendor: Optional[str] = None
    expense_date: str
    amount: float
    currency: Optional[str] = None

    model_config = {"from_attributes": True}


class UnbilledItemsResponse(BaseModel):
    project_id: int
    time_entries: List[UnbilledTimeEntry] = []
    expenses: List[UnbilledExpense] = []
    total_time_amount: float = 0.0
    total_expense_amount: float = 0.0
    grand_total: float = 0.0


class ProjectInvoiceRequest(BaseModel):
    """Request body to generate an invoice from unbilled items."""
    time_entry_ids: List[int] = Field(default_factory=list, max_length=1000)
    expense_ids: List[int] = Field(default_factory=list, max_length=1000)
    due_date: Optional[str] = None   # ISO date string, e.g. "2026-04-01"
    notes: Optional[str] = None


class ProjectInvoiceResponse(BaseModel):
    invoice_id: int
    invoice_number: str
    amount: float
    currency: str


# ---------------------------------------------------------------------------
# Monthly export
# ---------------------------------------------------------------------------

class TimeExportFilters(BaseModel):
    year: int
    month: int  # 1-12
    project_id: Optional[int] = None
    client_id: Optional[int] = None
    user_id: Optional[int] = None
    billable_only: bool = False


class TimeExportRow(BaseModel):
    """Mirrors one row in the 'Time Log' Excel sheet."""
    date: str                       # YYYY-MM-DD
    client_id: int
    client_name: str
    project_name: str
    task_name: Optional[str]
    description: Optional[str]
    notes: Optional[str]
    hours: float
    hourly_rate: float
    amount: float
    billable: bool
    status: str
    invoiced: bool
    invoice_number: Optional[str]


# ---------------------------------------------------------------------------
# CSV import
# ---------------------------------------------------------------------------

class TimeImportError(BaseModel):
    row: int
    message: str


class TimeImportResponse(BaseModel):
    created_clients: int = 0
    created_projects: int = 0
    reused_projects: int = 0
    created_tasks: int = 0
    created_time_entries: int = 0
    skipped_rows: int = 0
    ai_used: bool = False
    errors: List[TimeImportError] = []
