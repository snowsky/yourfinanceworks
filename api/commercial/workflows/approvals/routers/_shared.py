"""
Shared dependencies and utilities for approval routers.
"""

import logging
from fastapi import BackgroundTasks, Depends
from sqlalchemy.orm import Session

from core.models.database import get_db, get_tenant_context
from core.services.operation_notifications import QueuedNotifications
from commercial.workflows.approvals.services.approval_service import ApprovalService
from commercial.workflows.approvals.services.approval_permission_service import ApprovalPermissionService

logger = logging.getLogger(__name__)


def get_approval_service(background_tasks: BackgroundTasks, db: Session = Depends(get_db)) -> ApprovalService:
    """Get an approval service whose emails go out after the response."""
    return ApprovalService(db, QueuedNotifications(background_tasks, get_tenant_context()))


def get_approval_permission_service(db: Session = Depends(get_db)) -> ApprovalPermissionService:
    """Get approval permission service instance."""
    return ApprovalPermissionService(db)
