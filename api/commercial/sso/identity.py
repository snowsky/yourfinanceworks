"""Identity resolution for SSO callbacks.

Rules (both providers):
  * An account already linked to the provider identity (Google ``id`` / Azure ``oid``+``tid``)
    is matched by that identity, never by email.
  * Email is only used to link an existing account, create a new one, or consume an invite
    when the provider vouches for the email address. Otherwise an attacker who controls the
    email *claim* (but not the mailbox) could sign in as, or take the invite of, someone else.
  * An existing account linked to a *different* provider identity is never re-linked.

Google: ``verified_email`` from the userinfo endpoint.
Azure: the ``email``/``preferred_username`` claims are tenant-admin-settable in any Azure AD
directory, so they are trusted only when the token's ``tid`` is a directory this deployment
trusts (a single-tenant ``AZURE_TENANT_ID``, ``AZURE_ALLOWED_TENANT_IDS``, or the Microsoft
personal-account directory) or the token carries ``xms_edov`` (email domain owner verified).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from core.models.models import MasterUser

# Directory of Microsoft personal accounts (outlook.com, hotmail.com, ...): the sign-in
# address is owned and verified by Microsoft.
MSA_CONSUMER_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
_MULTI_TENANT_AUTHORITIES = {"common", "organizations", "consumers"}

Outcome = Literal["matched", "link", "create", "untrusted_email", "conflict"]


@dataclass(frozen=True)
class SSOResolution:
    outcome: Outcome
    user: Optional[MasterUser] = None

    @property
    def ok(self) -> bool:
        return self.outcome in ("matched", "link", "create")


def _truthy(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() in ("true", "1")) or value == 1


def azure_trusted_tenant_ids() -> set[str]:
    trusted = {MSA_CONSUMER_TENANT_ID}
    configured = (os.getenv("AZURE_TENANT_ID") or "common").strip().lower()
    if configured and configured not in _MULTI_TENANT_AUTHORITIES:
        trusted.add(configured)
    for tid in (os.getenv("AZURE_ALLOWED_TENANT_IDS") or "").split(","):
        if tid.strip():
            trusted.add(tid.strip().lower())
    return trusted


def azure_email_is_trusted(claims: dict[str, Any]) -> bool:
    tid = str(claims.get("tid") or "").lower()
    return tid in azure_trusted_tenant_ids() or _truthy(claims.get("xms_edov"))


def _find_by_email(db: Session, email: str) -> Optional[MasterUser]:
    return db.query(MasterUser).filter(func.lower(MasterUser.email) == email.lower()).first()


def resolve_google_user(
    db: Session, google_id: str, email: str, verified_email: bool
) -> SSOResolution:
    linked = db.query(MasterUser).filter(MasterUser.google_id == str(google_id)).first()
    if linked:
        return SSOResolution("matched", linked)
    if not verified_email:
        return SSOResolution("untrusted_email")
    existing = _find_by_email(db, email)
    if existing is None:
        return SSOResolution("create")
    if existing.google_id and existing.google_id != str(google_id):
        return SSOResolution("conflict", existing)
    return SSOResolution("link", existing)


def resolve_azure_user(db: Session, claims: dict[str, Any], email: str) -> SSOResolution:
    oid = str(claims.get("oid") or "")
    tid = str(claims.get("tid") or "")
    linked = (
        db.query(MasterUser)
        .filter(MasterUser.azure_ad_id == oid, MasterUser.azure_tenant_id == tid)
        .first()
    )
    if linked:
        return SSOResolution("matched", linked)
    if not azure_email_is_trusted(claims):
        return SSOResolution("untrusted_email")
    existing = _find_by_email(db, email)
    if existing is None:
        return SSOResolution("create")
    if existing.azure_ad_id and (existing.azure_ad_id != oid or existing.azure_tenant_id != tid):
        return SSOResolution("conflict", existing)
    return SSOResolution("link", existing)
