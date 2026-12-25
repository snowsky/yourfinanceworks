import pytest
from uuid import uuid4
import sys
import os
from datetime import datetime, timezone

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from core.models.models_per_tenant import Invoice, BankStatement

@pytest.fixture
def auth_headers(client: TestClient, open_signup):
    unique_email = f"test_review_{uuid4().hex}@example.com"
    reg_response = client.post(
        "/api/v1/auth/register",
        json={
            "email": unique_email,
            "password": "TestPass123!",
            "first_name": "Test",
            "last_name": "Reviewer"
        }
    )
    if reg_response.status_code not in (200, 201):
        print(f"Registration failed: {reg_response.text}")
        pytest.fail(f"Registration failed: {reg_response.text}")
    
    response = client.post(
        "/api/v1/auth/login",
        json={"email": unique_email, "password": "TestPass123!"}
    )
    if response.status_code != 200:
        print(f"Login failed: {response.text}")
        pytest.fail(f"Login failed: {response.text}")
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}

@pytest.fixture
def client_id(client: TestClient, auth_headers):
    unique_client_email = f"review_client_{uuid4().hex}@example.com"
    response = client.post(
        "/api/v1/clients/",
        json={
            "name": "Review Client",
            "email": unique_client_email
        },
        headers=auth_headers
    )
    if response.status_code not in (200, 201):
        print(f"Client creation failed: {response.text}")
        pytest.fail(f"Client creation failed: {response.text}")
    return response.json()["id"]

def test_a_new_invoice_is_not_reviewed(client: TestClient, auth_headers, client_id):
    response = client.post(
        "/api/v1/invoices/",
        json={"client_id": client_id, "amount": 100.00, "description": "Original Invoice", "status": "draft"},
        headers=auth_headers
    )

    assert response.status_code == 201
    assert response.json()["review_status"] == "not_started"

def test_invoice_accept_review(client: TestClient, auth_headers, client_id, db_session):
    # 1. Create Invoice
    response = client.post(
        "/api/v1/invoices/",
        json={
            "client_id": client_id,
            "amount": 100.00,
            "description": "Original Invoice",
            "status": "draft"
        },
        headers=auth_headers
    )
    invoice_id = response.json()["id"]

    # 2. Simulate Worker finding a diff
    # We need to find the correct invoice in the DB.
    # The tests usually run against a test DB.
    # We need to know the tenant ID or filter by ID.
    invoice_db = db_session.query(Invoice).filter(Invoice.id == invoice_id).first()
    
    # Ensure we found it (this relies on test utilizing the same DB as the API)
    # If API and Test run in same process/container, it works.
    if invoice_db:
        invoice_db.review_status = "diff_found"
        invoice_db.review_result = {
            "amount": 150.00,
            "description": "Reviewed Invoice"
        }
        invoice_db.reviewed_at = datetime.now(timezone.utc)
        db_session.commit()
    else:
        pytest.skip("Could not find invoice in DB to simulate worker")

    # 3. Call Accept Review
    response = client.post(f"/api/v1/invoices/{invoice_id}/accept-review", headers=auth_headers)
    assert response.status_code == 200
    updated_invoice = response.json()
    
    # 4. Verify Changes
    assert updated_invoice["amount"] == 150.00
    assert updated_invoice["description"] == "Reviewed Invoice"
    assert updated_invoice["review_status"] == "reviewed"

def test_invoice_re_review(client: TestClient, auth_headers, client_id, db_session, monkeypatch):
    monkeypatch.setattr(
        "commercial.ai.services.ai_config_service.AIConfigService.is_review_worker_enabled",
        lambda db: True,
    )
    # 1. Create Invoice
    response = client.post(
        "/api/v1/invoices/",
        json={
            "client_id": client_id,
            "amount": 100.00,
            "description": "Original Invoice",
            "status": "draft"
        },
        headers=auth_headers
    )
    invoice_id = response.json()["id"]
    
    # 2. Set status to 'reviewed' manually
    invoice_db = db_session.query(Invoice).filter(Invoice.id == invoice_id).first()
    if invoice_db:
        invoice_db.review_status = "reviewed"
        invoice_db.review_result = {"amount": 1}
        db_session.commit()

    # 3. The worker finds the invoice reset and finishes the review
    seen = {}

    class Worker:
        def publish_single_review_trigger(self, tenant_id, entity_type, entity_id):
            db_session.expire_all()
            queued = db_session.query(Invoice).filter(Invoice.id == entity_id).one()
            seen.update(type=entity_type, id=entity_id, status=queued.review_status, result=queued.review_result)
            queued.review_status = "reviewed"
            db_session.commit()

    monkeypatch.setattr("core.services.review_event_service.get_review_event_service", lambda: Worker())

    # 4. Call Review (Reset)
    response = client.post(f"/api/v1/invoices/{invoice_id}/review", headers=auth_headers)

    assert response.status_code == 200
    assert seen == {"type": "invoice", "id": invoice_id, "status": "pending", "result": None}
    assert response.json()["review_status"] == "reviewed"
