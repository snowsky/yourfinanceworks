from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from core.models.database import get_db
from core.models.models import MasterUser
from core.models.models_per_tenant import Client, ClientNote
from core.routers.auth import get_current_user
from core.schemas.crm import ClientNote as ClientNoteSchema
from core.schemas.crm import ClientNoteCreate
from core.utils.audit import log_audit_event
from core.utils.rbac import require_component_permission

router = APIRouter(prefix="/crm", tags=["crm"])


def _note_dict(note: ClientNote) -> dict:
    return {
        "id": note.id,
        "note": note.note,
        "user_id": note.user_id,
        "client_id": note.client_id,
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    }


def _get_client_or_404(db: Session, client_id: int) -> Client:
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    return client


def _get_note_or_404(db: Session, client_id: int, note_id: int) -> ClientNote:
    note = (
        db.query(ClientNote)
        .filter(ClientNote.id == note_id, ClientNote.client_id == client_id)
        .first()
    )
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


def _require_note_owner_or_admin(note: ClientNote, current_user: MasterUser) -> None:
    """current_user.role is the role in the active tenant."""
    if note.user_id == current_user.id:
        return
    if current_user.role == "admin" or getattr(current_user, "is_superuser", False):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only the note's author or an admin can change it.",
    )


def _audit(db: Session, current_user: MasterUser, action: str, note: ClientNote, client_id: int) -> None:
    # Note text is encrypted at rest; keep it out of the (unencrypted) audit log.
    log_audit_event(
        db=db,
        user_id=current_user.id,
        user_email=current_user.email,
        action=action,
        resource_type="client_note",
        resource_id=str(note.id),
        resource_name=f"Client {client_id} Note",
        details={"client_id": client_id, "note_id": note.id},
        status="success",
    )


@router.post("/clients/{client_id}/notes", response_model=ClientNoteSchema)
async def create_client_note(
    client_id: int,
    note: ClientNoteCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_component_permission(db, current_user, "customers", "user", "add client notes")
    _get_client_or_404(db, client_id)

    now = datetime.now(timezone.utc)
    db_note = ClientNote(
        **note.model_dump(),
        client_id=client_id,
        user_id=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(db_note)
    db.commit()
    db.refresh(db_note)
    _audit(db, current_user, "CREATE", db_note, client_id)
    return _note_dict(db_note)


@router.put("/clients/{client_id}/notes/{note_id}", response_model=ClientNoteSchema)
async def update_client_note(
    client_id: int,
    note_id: int,
    note: ClientNoteCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_component_permission(db, current_user, "customers", "user", "edit client notes")
    _get_client_or_404(db, client_id)
    db_note = _get_note_or_404(db, client_id, note_id)
    _require_note_owner_or_admin(db_note, current_user)

    db_note.note = note.note
    db_note.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(db_note)
    _audit(db, current_user, "UPDATE", db_note, client_id)
    return _note_dict(db_note)


@router.delete("/clients/{client_id}/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client_note(
    client_id: int,
    note_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    require_component_permission(db, current_user, "customers", "user", "delete client notes")
    _get_client_or_404(db, client_id)
    db_note = _get_note_or_404(db, client_id, note_id)
    _require_note_owner_or_admin(db_note, current_user)

    db.delete(db_note)
    db.commit()
    _audit(db, current_user, "DELETE", db_note, client_id)


@router.get("/clients/{client_id}/notes", response_model=List[ClientNoteSchema])
async def get_client_notes(
    client_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
):
    _get_client_or_404(db, client_id)
    notes = (
        db.query(ClientNote)
        .filter(ClientNote.client_id == client_id)
        .order_by(ClientNote.created_at.desc(), ClientNote.id.desc())
        .all()
    )
    return [_note_dict(n) for n in notes]
