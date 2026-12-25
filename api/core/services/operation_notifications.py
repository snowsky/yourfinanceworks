"""Shared 'best-effort operation notification' used by route handlers and the
in-process AI client, so the notification orchestration lives in exactly one place."""

import logging
from contextlib import contextmanager

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from core.services.notification_service import NotificationService
from core.services.email_service import EmailService, EmailProviderConfig, EmailProvider

logger = logging.getLogger(__name__)


def _tenant_company_name(tenant_id: int) -> str:
    from config import APP_NAME
    from core.models.database import get_master_db
    from core.models.models import Tenant

    master_db = next(get_master_db())
    try:
        tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
        return tenant.name if tenant else APP_NAME
    finally:
        master_db.close()


def maybe_send_operation_notification(
    db: Session,
    *,
    event_type: str,
    user_id: int,
    tenant_id: int,
    resource_type: str,
    resource_id: str,
    resource_name: str,
    details: dict,
) -> None:
    """Send an operation notification if the tenant has email enabled. Never raises."""
    try:
        from core.models.models_per_tenant import Settings

        email_settings = db.query(Settings).filter(Settings.key == "email_config").first()
        if not (email_settings and email_settings.value and email_settings.value.get("enabled")):
            return

        ecd = email_settings.value
        config = EmailProviderConfig(
            provider=EmailProvider(ecd["provider"]),
            from_email=ecd.get("from_email"),
            from_name=ecd.get("from_name"),
            aws_access_key_id=ecd.get("aws_access_key_id"),
            aws_secret_access_key=ecd.get("aws_secret_access_key"),
            aws_region=ecd.get("aws_region"),
            azure_connection_string=ecd.get("azure_connection_string"),
            mailgun_api_key=ecd.get("mailgun_api_key"),
            mailgun_domain=ecd.get("mailgun_domain"),
        )
        notification_service = NotificationService(db, EmailService(config))
        sent = notification_service.send_operation_notification(
            event_type=event_type,
            user_id=user_id,
            resource_type=resource_type,
            resource_id=resource_id,
            resource_name=resource_name,
            details=details,
            company_name=_tenant_company_name(tenant_id),
        )
        if not sent:
            logger.warning("%s notification for user %s was not delivered", event_type, user_id)
    except Exception as e:  # noqa: BLE001 - notifications must never break the operation
        logger.warning("Failed to send %s notification: %s", event_type, e)


@contextmanager
def _tenant_session(tenant_id: int):
    """A session of its own: the request's session is closed once the response is sent."""
    from core.models.database import clear_tenant_context, set_tenant_context
    from core.services.tenant_database_manager import tenant_db_manager

    set_tenant_context(tenant_id)
    db = None
    try:
        db = tenant_db_manager.get_tenant_session(tenant_id)()
        yield db
    finally:
        clear_tenant_context()
        if db is not None:
            db.close()


def deliver_operation_notification(tenant_id: int, **event) -> None:
    """Background task: send one notification. Never raises."""
    try:
        with _tenant_session(tenant_id) as db:
            maybe_send_operation_notification(db, tenant_id=tenant_id, **event)
    except Exception as e:  # noqa: BLE001 - the operation it reports on is already done
        logger.warning("Failed to deliver %s notification: %s", event.get("event_type"), e)


class QueuedNotifications:
    """Stands in for NotificationService in a request: notifications go out after the
    response, so a slow mail server delays nobody and a failed request sends nothing."""

    def __init__(self, background_tasks: BackgroundTasks, tenant_id: int):
        self._tasks = background_tasks
        self._tenant_id = tenant_id

    def send_operation_notification(self, **event) -> bool:
        self._tasks.add_task(deliver_operation_notification, self._tenant_id, **event)
        return True
