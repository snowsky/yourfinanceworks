"""Invoice payment reminders (dunning).

Emails clients about unpaid invoices on a tenant-configurable cadence of
day-offsets relative to the due date (negative = before due, 0 = on the due
date, positive = after). Driven from the background scheduler loop.

Idempotency: each invoice records ``reminder_last_offset`` — the most-advanced
cadence step already emailed. The pass only ever sends a *more advanced* step,
so it never resends (safe to run on every loop tick) and naturally collapses
missed steps into a single "most relevant" reminder.

Opt-in: gated by ``invoice_settings.payment_reminders_enabled`` (default off),
so enabling email config alone never surprises clients.
"""

import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from core.models.models_per_tenant import Client, Invoice, Settings
from core.services.client_email import build_tenant_email_service
from core.services.email_service import EmailMessage
from core.services.invoice_branding import get_invoice_branding
from core.services.notification_templates import (
    DUNNING_HTML_TEMPLATE,
    DUNNING_TEXT_TEMPLATE,
)
from core.utils.feature_gate import feature_enabled

logger = logging.getLogger(__name__)

# Statuses worth chasing: issued/unpaid, not draft/paid/cancelled.
DUNNABLE_STATUSES = ("sent", "pending", "overdue", "partially_paid")


def _status_line(days_since_due: int) -> str:
    if days_since_due < 0:
        n = -days_since_due
        return f"due in {n} day{'s' if n != 1 else ''}"
    if days_since_due == 0:
        return "due today"
    return f"{days_since_due} day{'s' if days_since_due != 1 else ''} overdue"


def _tone(days_since_due: int) -> Dict[str, str]:
    """Escalating presentation by lateness. Colors are status colors
    (blue/amber/red), deliberately independent of tenant branding."""
    if days_since_due < 0:
        return {
            "subject_prefix": "Upcoming payment",
            "badge_label": "Payment due soon",
            "intro_line": "This is a friendly heads-up about",
            "badge_bg": "#eff6ff",
            "urgency_color": "#1d4ed8",
        }
    if days_since_due < 7:
        return {
            "subject_prefix": "Payment reminder",
            "badge_label": "Payment reminder",
            "intro_line": "This is a friendly reminder about",
            "badge_bg": "#fffbeb",
            "urgency_color": "#b45309",
        }
    return {
        "subject_prefix": "Overdue notice",
        "badge_label": "Overdue",
        "intro_line": "This is a notice regarding",
        "badge_bg": "#fef2f2",
        "urgency_color": "#b91c1c",
    }


def _build_portal_pay_url(tenant_db: Session) -> Optional[str]:
    """Login-protected client-portal URL for the current tenant, or None.

    Mirrors the send-invoice email's link policy; a background pass must
    never mint public share links. Best-effort: any failure means no link.

    ``tenant_db`` is the *tenant* session used only for the feature-gate
    check; the master DB is opened internally to resolve the tenant record.
    """
    try:
        frontend = os.getenv("FRONTEND_URL", "").rstrip("/")
        # The URL lands in an email href; only emit a real http(s) origin so a
        # misconfigured FRONTEND_URL (e.g. a javascript: value) can't produce a
        # dangerous link. HTML autoescape does not catch javascript: schemes.
        if not frontend.startswith(("http://", "https://")):
            return None
        if not feature_enabled("client_portal", tenant_db):
            return None

        from core.models.database import get_tenant_context
        from core.models.models import Tenant
        from core.services.client_portal_auth import get_or_create_portal_public_id
        from core.services.tenant_database_manager import tenant_db_manager

        tenant_id = get_tenant_context()
        master_factory = tenant_db_manager.master_session
        if not tenant_id or master_factory is None:
            return None
        master_db = master_factory()
        try:
            tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
            if not tenant:
                return None
            return f"{frontend}/portal/{get_or_create_portal_public_id(tenant, master_db)}"
        finally:
            master_db.close()
    except Exception as e:  # never let link plumbing break the dunning pass
        logger.warning(f"No portal link for dunning email: {e}")
        return None


class InvoiceDunningService:
    def __init__(self, db: Session):
        self.db = db

    def _config(self) -> Optional[Dict[str, Any]]:
        record = (
            self.db.query(Settings).filter(Settings.key == "invoice_settings").first()
        )
        return record.value if record else None

    def process(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Send any due reminders for the current tenant. Returns a stats dict."""
        now = now or datetime.now(timezone.utc)
        cfg = self._config() or {}

        if not cfg.get("payment_reminders_enabled"):
            return {"status": "skipped", "reason": "disabled"}

        cadence = self._normalize_cadence(cfg.get("reminder_cadence"))
        if not cadence:
            return {"status": "skipped", "reason": "no_cadence"}

        email_service = build_tenant_email_service(self.db)
        if email_service is None:
            return {"status": "skipped", "reason": "email_not_configured"}

        company_name = email_service.config.from_name or ""
        # Portal URL is tenant-scoped; compute once for the entire pass.
        pay_url = _build_portal_pay_url(self.db)
        branding = get_invoice_branding(self.db)
        today = now.date()

        invoices: List[Invoice] = (
            self.db.query(Invoice)
            .filter(
                Invoice.status.in_(DUNNABLE_STATUSES),
                Invoice.due_date.isnot(None),
                Invoice.is_deleted == False,  # noqa: E712
            )
            .all()
        )

        sent = 0
        for inv in invoices:
            try:
                if self._maybe_send(inv, cadence, today, email_service, company_name, pay_url, branding):
                    sent += 1
            except Exception as e:  # one bad invoice must not abort the batch
                logger.warning(f"Dunning failed for invoice {inv.id}: {e}")
                self.db.rollback()

        return {"status": "ok", "sent": sent, "scanned": len(invoices)}

    def _claim_step(self, inv: Invoice, previous: Optional[int], step: int) -> bool:
        """Record that ``step`` is being sent, before the email goes out.

        Compare-and-swap on the stored step, committed immediately: a second worker (or a
        later tick after a crash) sees the step as taken and does not send it again.
        Returns False when someone else got there first.
        """
        offset = Invoice.reminder_last_offset
        claimed = (
            self.db.query(Invoice)
            .filter(Invoice.id == inv.id, offset.is_(None) if previous is None else offset == previous)
            .update(
                {"reminder_last_offset": step, "reminder_last_sent_at": datetime.now(timezone.utc)},
                synchronize_session=False,
            )
        )
        self.db.commit()
        return bool(claimed)

    def _release_step(self, inv_id: int, previous: Optional[int], previous_sent_at, step: int) -> None:
        """Undo a claim whose email did not go out, so the next tick tries again."""
        self.db.query(Invoice).filter(
            Invoice.id == inv_id, Invoice.reminder_last_offset == step
        ).update(
            {"reminder_last_offset": previous, "reminder_last_sent_at": previous_sent_at},
            synchronize_session=False,
        )
        self.db.commit()

    @staticmethod
    def _normalize_cadence(raw: Any) -> List[int]:
        if not isinstance(raw, (list, tuple)):
            return []
        out = set()
        for v in raw:
            try:
                out.add(int(v))
            except (TypeError, ValueError):
                continue
        return sorted(out)

    def _maybe_send(
        self,
        inv: Invoice,
        cadence: List[int],
        today,
        email_service,
        company_name: str,
        pay_url: Optional[str],
        branding: Dict[str, Any],
    ) -> bool:
        days_since_due = (today - inv.due_date.date()).days

        # The most-advanced cadence step whose date has arrived.
        reached = [step for step in cadence if days_since_due >= step]
        if not reached:
            return False
        step = max(reached)

        if inv.reminder_last_offset is not None and step <= inv.reminder_last_offset:
            return False  # already sent this (or a later) step

        client = self.db.query(Client).filter(Client.id == inv.client_id).first()
        to_email = getattr(client, "email", None) if client else None
        if not to_email:
            return False

        tone = _tone(days_since_due)
        subject = f"{tone['subject_prefix']} — invoice {inv.number}"
        context = {
            "client_name": client.name or "there",
            "invoice_number": inv.number,
            "amount": f"{float(inv.amount):,.2f}",
            "currency": inv.currency or "",
            "due_date": inv.due_date.date().isoformat(),
            "status_line": _status_line(days_since_due),
            "company_name": company_name,
            "badge_label": tone["badge_label"],
            "intro_line": tone["intro_line"],
            "badge_bg": tone["badge_bg"],
            "urgency_color": tone["urgency_color"],
            "subject_prefix": tone["subject_prefix"],
            "title": subject,
            "pay_url": pay_url or "",
            "brand_color": branding["brand_color"],
            "footer_text": branding["footer_text"].strip(),
        }
        message = EmailMessage(
            to_email=to_email,
            to_name=client.name or "",
            subject=subject,
            html_body=DUNNING_HTML_TEMPLATE.render(**context),
            text_body=DUNNING_TEXT_TEMPLATE.render(**context),
            from_email=email_service.config.from_email,
            from_name=company_name,
        )
        previous, previous_sent_at, inv_id = inv.reminder_last_offset, inv.reminder_last_sent_at, inv.id
        if not self._claim_step(inv, previous, step):
            return False  # another worker already took this step

        try:
            delivered = email_service.send_email(message)
        except Exception:
            self._release_step(inv_id, previous, previous_sent_at, step)
            raise
        if not delivered:
            self._release_step(inv_id, previous, previous_sent_at, step)
            return False
        return True
