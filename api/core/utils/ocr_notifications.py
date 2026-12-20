"""
Invoice OCR completion notification.

The in-memory OCR notification manager that used to live here only wrote log lines
(nothing read it back), so it was removed; this one function sends a real notification.
"""

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


async def notify_invoice_ocr_complete(db, task_id: str, user_id: int, tenant_id: int):
    """Send notification when invoice OCR processing is complete."""
    try:
        from core.utils.notifications import send_notification

        notification_data = {
            "task_id": task_id,
            "tenant_id": tenant_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        send_notification(
            db=db,
            event_type="invoice_ocr_complete",
            user_id=user_id,
            resource_type="invoice",
            resource_id=task_id,
            resource_name="Invoice PDF Processing",
            details=notification_data,
        )

        logger.info(f"Sent invoice OCR completion notification: task_id={task_id}, user_id={user_id}")

    except Exception as e:
        logger.error(f"Failed to send invoice OCR notification: {e}")
