"""
Prompt Management API Routes

REST API for managing AI prompt templates with admin interface support.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks

logger = logging.getLogger(__name__)
from sqlalchemy.orm import Session
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator

from core.models.database import get_db, get_tenant_context
from commercial.prompt_management.models.prompt_templates import PromptTemplate
from commercial.prompt_management.models.prompt_improvement_job import PromptImprovementJob
from commercial.prompt_management.services.prompt_service import (
    PromptService,
    default_update_available,
    get_prompt_service,
    is_customized,
)
from core.routers.auth import get_current_user
from core.models.models import MasterUser
from core.utils.feature_gate import require_feature
from core.services.tenant_database_manager import tenant_db_manager
from core.utils.audit import log_audit_event

router = APIRouter(prefix="/prompts", tags=["prompt-management"])


def get_tenant_db(current_user: MasterUser = Depends(get_current_user)):
    """Get tenant database session for prompt operations."""
    session = tenant_db_manager.get_tenant_session(current_user.tenant_id)()
    try:
        yield session
    finally:
        session.close()


# Pydantic models for API
class PromptTemplateCreate(BaseModel):
    name: str = Field(..., description="Unique template name")
    category: str = Field(..., description="Template category")
    template_content: str = Field(..., description="Template content with variable placeholders")
    description: Optional[str] = Field(None, description="Optional description")
    template_variables: Optional[List[str]] = Field(None, description="List of variable names")
    output_format: str = Field("json", description="Expected output format")
    default_values: Optional[Dict[str, Any]] = Field(None, description="Default variable values")
    provider_overrides: Optional[Dict[str, str]] = Field(None, description="Provider-specific overrides")


class PromptTemplateUpdate(BaseModel):
    template_content: Optional[str] = Field(None, description="Template content")
    description: Optional[str] = Field(None, description="Template description")
    template_variables: Optional[List[str]] = Field(None, description="Template variables")
    output_format: Optional[str] = Field(None, description="Output format")
    default_values: Optional[Dict[str, Any]] = Field(None, description="Default values")
    provider_overrides: Optional[Dict[str, str]] = Field(None, description="Provider overrides")
    is_active: Optional[bool] = Field(None, description="Active status")


class PromptTemplateResponse(BaseModel):
    id: int
    name: str
    category: str
    description: Optional[str] = None
    template_content: str
    template_variables: Optional[List[str]] = None
    output_format: str
    default_values: Optional[Dict[str, Any]] = None
    provider_overrides: Optional[Dict[str, str]] = None
    version: int
    is_active: bool
    created_at: str
    updated_at: Optional[str] = None
    created_by: Optional[int] = None
    updated_by: Optional[int] = None
    # Tenant edited this prompt; shipped-default updates no longer apply to it.
    is_customized: bool = False
    # A newer shipped default exists than the one this customisation was based on.
    default_update_available: bool = False

    class Config:
        from_attributes = True

    @field_validator('template_variables', 'default_values', 'provider_overrides', mode='before')
    @classmethod
    def parse_json_fields(cls, v: Any) -> Any:
        if isinstance(v, str):
            try:
                import json
                return json.loads(v)
            except json.JSONDecodeError:
                return v
        return v


class PromptTestRequest(BaseModel):
    variables: Dict[str, Any] = Field(..., description="Variables for template rendering")
    provider_name: Optional[str] = Field(None, description="Provider for override testing")

    @field_validator('variables', mode='before')
    @classmethod
    def parse_variables(cls, v: Any) -> Any:
        if isinstance(v, str):
            try:
                import json
                return json.loads(v)
            except json.JSONDecodeError:
                raise ValueError("variables must be a valid JSON object or dictionary")
        return v


class PromptUsageStats(BaseModel):
    total_usage: int
    successful_usage: int
    success_rate: float
    avg_processing_time_ms: float
    total_tokens: int
    provider_stats: Dict[str, Any]
    days_analyzed: int


@router.get("/", response_model=List[PromptTemplateResponse])
async def list_prompts(
    category: Optional[str] = Query(None, description="Filter by category"),
    active_only: bool = Query(True, description="Only return active templates"),
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """List all prompt templates."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    templates = prompt_service.list_prompts(category=category, active_only=active_only)

    return [
        PromptTemplateResponse(
            id=t.id,
            name=t.name,
            category=t.category,
            description=t.description,
            template_content=t.template_content,
            template_variables=t.template_variables,
            output_format=t.output_format,
            default_values=t.default_values,
            provider_overrides=t.provider_overrides,
            version=t.version,
            is_active=t.is_active,
            created_at=t.created_at.isoformat() if t.created_at else "",
            updated_at=t.updated_at.isoformat() if t.updated_at else None,
            created_by=t.created_by,
            updated_by=t.updated_by,
            is_customized=is_customized(t),
            default_update_available=default_update_available(t),
        )
        for t in templates
    ]


@router.post("/", response_model=PromptTemplateResponse)
async def create_prompt_template(
    prompt_data: PromptTemplateCreate,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Create a new prompt template."""
    # Check feature gate for prompt management
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    prompt_service = get_prompt_service(db)
    template = prompt_service.create_prompt(
        name=prompt_data.name,
        category=prompt_data.category,
        template_content=prompt_data.template_content,
        description=prompt_data.description,
        template_variables=prompt_data.template_variables,
        output_format=prompt_data.output_format,
        default_values=prompt_data.default_values,
        provider_overrides=prompt_data.provider_overrides,
        created_by=current_user.id
    )

    # Log audit event
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="CREATE",
        resource_type="prompt_template",
        resource_id=str(template.id),
        resource_name=template.name,
        details={
            "category": template.category,
            "version": template.version,
            "description": template.description
        },
        ip_address=None,
        user_agent=None,
        status="success",
        error_message=None
    )

    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        category=template.category,
        description=template.description,
        template_content=template.template_content,
        template_variables=template.template_variables,
        output_format=template.output_format,
        default_values=template.default_values,
        provider_overrides=template.provider_overrides,
        version=template.version,
        is_active=template.is_active,
        created_at=template.created_at.isoformat() if template.created_at else "",
        updated_at=template.updated_at.isoformat() if template.updated_at else None,
        created_by=template.created_by,
        updated_by=template.updated_by
    )


@router.put("/{name}", response_model=PromptTemplateResponse)
async def update_prompt_template(
    name: str,
    prompt_data: PromptTemplateUpdate,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Update an existing prompt template."""
    # Check feature gate for prompt management
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    prompt_service = get_prompt_service(db)

    # Get the current template before update for audit comparison
    current_template = prompt_service._get_template(name)
    
    # Convert to dict, excluding None values
    updates = {k: v for k, v in prompt_data.dict().items() if v is not None}

    template = prompt_service.update_prompt(
        name=name,
        updates=updates,
        updated_by=current_user.id
    )

    if not template:
        raise HTTPException(status_code=404, detail=f"Prompt template '{name}' not found")

    # Build detailed change log for audit
    changes = {}
    if current_template:
        for key, new_value in updates.items():
            old_value = getattr(current_template, key, None)
            if old_value != new_value:
                changes[key] = {
                    "old_value": old_value,
                    "new_value": new_value
                }
    else:
        # If no previous template, all updates are new
        changes = {k: {"old_value": None, "new_value": v} for k, v in updates.items()}

    # Log audit event with detailed changes
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="UPDATE",
        resource_type="prompt_template",
        resource_id=str(template.id),
        resource_name=template.name,
        details={
            "category": template.category,
            "version": template.version,
            "changes": changes
        },
        ip_address=None,
        user_agent=None,
        status="success",
        error_message=None
    )

    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        category=template.category,
        description=template.description,
        template_content=template.template_content,
        template_variables=template.template_variables,
        output_format=template.output_format,
        default_values=template.default_values,
        provider_overrides=template.provider_overrides,
        version=template.version,
        is_active=template.is_active,
        created_at=template.created_at.isoformat() if template.created_at else "",
        updated_at=template.updated_at.isoformat() if template.updated_at else None,
        created_by=template.created_by,
        updated_by=template.updated_by
    )


@router.post("/{name}/test")
async def test_prompt_template(
    name: str,
    test_request: PromptTestRequest,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Test a prompt template with provided variables."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)

    try:
        rendered_prompt = prompt_service.get_prompt(
            name=name,
            variables=test_request.variables,
            provider_name=test_request.provider_name
        )

        return {
            "success": True,
            "rendered_prompt": rendered_prompt,
            "variables_used": list(test_request.variables.keys()),
            "provider_override": test_request.provider_name
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "rendered_prompt": None
        }


@router.get("/usage-stats", response_model=PromptUsageStats)
async def get_usage_stats(
    days: int = Query(30, description="Number of days to analyze"),
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get usage statistics for all prompts."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    stats = prompt_service.get_usage_stats(days=days)

    return PromptUsageStats(**stats)


@router.get("/{name}/usage-stats", response_model=PromptUsageStats)
async def get_prompt_usage_stats(
    name: str,
    days: int = Query(30, description="Number of days to analyze"),
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get usage statistics for a specific prompt template."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    stats = prompt_service.get_usage_stats(template_name=name, days=days)

    return PromptUsageStats(**stats)


@router.get("/categories/list")
async def list_prompt_categories(
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """List all available prompt categories."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    try:
        categories = db.query(PromptTemplate.category).distinct().all()
        return {"categories": [cat[0] for cat in categories if cat[0]]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list categories: {str(e)}")


@router.get("/usage-stats/global", response_model=PromptUsageStats)
async def get_global_usage_stats(
    days: int = Query(30, description="Number of days to analyze"),
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get global usage statistics for all prompts."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    stats = prompt_service.get_usage_stats(days=days)

    return PromptUsageStats(**stats)


@router.get("/defaults/list", response_model=List[PromptTemplateResponse])
async def list_default_prompts(
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """List all default prompt templates."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)
    
    prompt_service = get_prompt_service(db)
    templates = prompt_service.list_default_prompts()

    return [
        PromptTemplateResponse(
            id=t.id,
            name=t.name,
            category=t.category,
            description=t.description,
            template_content=t.template_content,
            template_variables=t.template_variables,
            output_format=t.output_format,
            default_values=t.default_values,
            provider_overrides=t.provider_overrides,
            version=t.version,
            is_active=t.is_active,
            created_at=t.created_at.isoformat() if t.created_at else "",
            updated_at=t.updated_at.isoformat() if t.updated_at else None
        )
        for t in templates
    ]


@router.delete("/{name}")
async def delete_prompt_template(
    name: str,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Delete a prompt template."""
    # Check feature gate for prompt management
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    prompt_service = get_prompt_service(db)
    success = prompt_service.delete_prompt(name, updated_by=current_user.id)

    if not success:
        raise HTTPException(status_code=404, detail=f"Prompt template '{name}' not found")

    # Log audit event
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="DELETE",
        resource_type="prompt_template",
        resource_id=None,
        resource_name=name,
        details={
            "action": "deleted_all_versions"
        },
        ip_address=None,
        user_agent=None,
        status="success",
        error_message=None
    )

    return {"message": f"Prompt template '{name}' deleted successfully"}


@router.post("/{name}/reset")
async def reset_prompt_to_default(
    name: str,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Reset a prompt template to its default version."""
    # Check feature gate for prompt management
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    prompt_service = get_prompt_service(db)
    template = prompt_service.reset_prompt_to_default(name, updated_by=current_user.id)

    if not template:
        raise HTTPException(status_code=404, detail=f"Prompt template '{name}' not found or no default available")

    # Log audit event
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="RESET",
        resource_type="prompt_template",
        resource_id=str(template.id),
        resource_name=template.name,
        details={
            "reset_to_default": True,
            "new_version": template.version,
            "category": template.category
        },
        ip_address=None,
        user_agent=None,
        status="success",
        error_message=None
    )

    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        category=template.category,
        description=template.description,
        template_content=template.template_content,
        template_variables=template.template_variables,
        output_format=template.output_format,
        default_values=template.default_values,
        provider_overrides=template.provider_overrides,
        version=template.version,
        is_active=template.is_active,
        created_at=template.created_at.isoformat() if template.created_at else "",
        updated_at=template.updated_at.isoformat() if template.updated_at else None,
        created_by=template.created_by,
        updated_by=template.updated_by
    )


@router.get("/{name}/versions", response_model=List[PromptTemplateResponse])
async def list_prompt_versions(
    name: str,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """List all versions of a specific prompt template."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    templates = prompt_service.list_prompt_versions(name)

    return [
        PromptTemplateResponse(
            id=t.id,
            name=t.name,
            category=t.category,
            description=t.description,
            template_content=t.template_content,
            template_variables=t.template_variables,
            output_format=t.output_format,
            default_values=t.default_values,
            provider_overrides=t.provider_overrides,
            version=t.version,
            is_active=t.is_active,
            created_at=t.created_at.isoformat() if t.created_at else "",
            updated_at=t.updated_at.isoformat() if t.updated_at else None
        )
        for t in templates
    ]


@router.post("/{name}/versions/{version}/restore")
async def restore_prompt_version(
    name: str,
    version: int,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Restore a specific version of a prompt template."""
    # Check feature gate for prompt management
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    prompt_service = get_prompt_service(db)
    template = prompt_service.restore_prompt_version(name, version, updated_by=current_user.id)

    if not template:
        raise HTTPException(status_code=404, detail=f"Prompt template '{name}' version {version} not found")

    # Log audit event
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action="RESTORE",
        resource_type="prompt_template",
        resource_id=str(template.id),
        resource_name=template.name,
        details={
            "restored_from_version": version,
            "new_version": template.version,
            "category": template.category
        },
        ip_address=None,
        user_agent=None,
        status="success",
        error_message=None
    )

    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        category=template.category,
        description=template.description,
        template_content=template.template_content,
        template_variables=template.template_variables,
        output_format=template.output_format,
        default_values=template.default_values,
        provider_overrides=template.provider_overrides,
        version=template.version,
        is_active=template.is_active,
        created_at=template.created_at.isoformat() if template.created_at else "",
        updated_at=template.updated_at.isoformat() if template.updated_at else None,
        created_by=template.created_by,
        updated_by=template.updated_by
    )


# ---------------------------------------------------------------------------
# Prompt Improvement (AI-assisted from chat)
# ---------------------------------------------------------------------------

class PromptImprovementRequest(BaseModel):
    message: str = Field(..., description="User's plain-language complaint")
    document_id: Optional[int] = Field(None, description="ID of the document that failed")
    document_type: Optional[str] = Field(None, description="invoice | expense | bank_statement | portfolio")


class IterationEntry(BaseModel):
    iteration: int
    prompt_preview: str
    evaluation: str
    reason: str


class PromptImprovementJobResponse(BaseModel):
    job_id: int
    status: str
    prompt_name: Optional[str] = None
    prompt_category: Optional[str] = None
    current_iteration: int
    max_iterations: int
    iteration_log: Optional[List[Dict[str, Any]]] = None
    result_summary: Optional[str] = None
    error_message: Optional[str] = None
    created_at: str
    completed_at: Optional[str] = None

    class Config:
        from_attributes = True


async def _run_improvement_loop_bg(job_id: int, tenant_id: int):
    """Background task wrapper that creates its own DB session."""
    from commercial.prompt_management.services.prompt_improvement_service import run_improvement_loop
    await run_improvement_loop(job_id, tenant_id)


@router.post("/improve", response_model=PromptImprovementJobResponse)
async def start_prompt_improvement(
    request: PromptImprovementRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Start an AI-assisted prompt improvement job from a user chat message.

    Synchronously identifies the affected prompt (~1s), creates the job record,
    then schedules the improvement loop as a background task.
    """
    from core.utils.feature_gate import check_feature
    check_feature("prompt_management", db)

    from commercial.prompt_management.services.prompt_improvement_service import PromptImprovementService

    svc = PromptImprovementService(db)

    # Identify affected prompt synchronously (fast)
    try:
        identified = await svc.identify_affected_prompt(
            message=request.message,
            document_type=request.document_type,
        )
        prompt_name = identified.get("prompt_name")
        prompt_category = identified.get("category")
    except Exception as e:
        logger.warning(f"Prompt identification failed, using generic fallback: {e}")
        prompt_name = None
        prompt_category = None

    # Create job record
    job = PromptImprovementJob(
        user_id=current_user.id,
        tenant_id=current_user.tenant_id,
        user_message=request.message,
        document_id=request.document_id,
        document_type=request.document_type,
        prompt_name=prompt_name,
        prompt_category=prompt_category,
        status="pending",
        max_iterations=5,
        iteration_log=[],
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    # Schedule background loop
    background_tasks.add_task(_run_improvement_loop_bg, job.id, current_user.tenant_id)

    return PromptImprovementJobResponse(
        job_id=job.id,
        status=job.status,
        prompt_name=job.prompt_name,
        prompt_category=job.prompt_category,
        current_iteration=job.current_iteration or 0,
        max_iterations=job.max_iterations,
        iteration_log=job.iteration_log or [],
        result_summary=job.result_summary,
        error_message=job.error_message,
        created_at=job.created_at.isoformat() if job.created_at else "",
        completed_at=job.completed_at.isoformat() if job.completed_at else None,
    )


@router.get("/improve/{job_id}", response_model=PromptImprovementJobResponse)
async def get_improvement_job(
    job_id: int,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """Get the current state of a prompt improvement job (used for polling)."""
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    job = db.query(PromptImprovementJob).filter(PromptImprovementJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail=f"Improvement job {job_id} not found")

    return PromptImprovementJobResponse(
        job_id=job.id,
        status=job.status,
        prompt_name=job.prompt_name,
        prompt_category=job.prompt_category,
        current_iteration=job.current_iteration or 0,
        max_iterations=job.max_iterations,
        iteration_log=job.iteration_log or [],
        result_summary=job.result_summary,
        error_message=job.error_message,
        created_at=job.created_at.isoformat() if job.created_at else "",
        completed_at=job.completed_at.isoformat() if job.completed_at else None,
    )


@router.get("/improve", response_model=List[PromptImprovementJobResponse])
async def list_improvement_jobs(
    limit: int = Query(10, description="Max number of jobs to return"),
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """List recent prompt improvement jobs."""
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    jobs = (
        db.query(PromptImprovementJob)
        .filter(PromptImprovementJob.user_id == current_user.id)
        .order_by(PromptImprovementJob.created_at.desc())
        .limit(limit)
        .all()
    )

    return [
        PromptImprovementJobResponse(
            job_id=j.id,
            status=j.status,
            prompt_name=j.prompt_name,
            prompt_category=j.prompt_category,
            current_iteration=j.current_iteration or 0,
            max_iterations=j.max_iterations,
            iteration_log=j.iteration_log or [],
            result_summary=j.result_summary,
            error_message=j.error_message,
            created_at=j.created_at.isoformat() if j.created_at else "",
            completed_at=j.completed_at.isoformat() if j.completed_at else None,
        )
        for j in jobs
    ]


@router.get("/{name}", response_model=PromptTemplateResponse)
async def get_prompt_template(
    name: str,
    db: Session = Depends(get_tenant_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get a specific prompt template by name."""
    # Check feature gate for prompt management (read access)
    from core.utils.feature_gate import check_feature_read_only
    check_feature_read_only("prompt_management", db)

    prompt_service = get_prompt_service(db)
    template = prompt_service._get_template(name)

    if not template:
        raise HTTPException(status_code=404, detail=f"Prompt template '{name}' not found")

    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        category=template.category,
        description=template.description,
        template_content=template.template_content,
        template_variables=template.template_variables,
        output_format=template.output_format,
        default_values=template.default_values,
        provider_overrides=template.provider_overrides,
        version=template.version,
        is_active=template.is_active,
        created_at=template.created_at.isoformat() if template.created_at else "",
        updated_at=template.updated_at.isoformat() if template.updated_at else None,
        created_by=template.created_by,
        updated_by=template.updated_by
    )
