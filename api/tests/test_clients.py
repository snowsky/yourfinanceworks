import pytest
from uuid import uuid4
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

# The database is shared between tests, and client emails must be unique.
CLIENT_EMAIL = None


@pytest.fixture(autouse=True)
def client_email():
    global CLIENT_EMAIL
    CLIENT_EMAIL = f"client_{uuid4().hex}@example.com"

@pytest.fixture(autouse=True)
def open_signup(monkeypatch):
    """Without a licence only the first user may sign up; these tests need their own."""
    monkeypatch.setattr(
        "core.services.license_service.LicenseService.get_license_status",
        lambda self: {"allow_password_signup": True},
    )
    monkeypatch.setattr(
        "core.services.license_service.LicenseService.get_max_tenants", lambda self: 1000
    )

@pytest.fixture
def auth_headers(client: TestClient, test_user_registry):
    # Create and login user
    unique_email = f"test_{uuid4().hex}@example.com"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": unique_email,
            "password": "Test-Only-Passw0rd!",
            "first_name": "Test",
            "last_name": "User"
        }
    )
    test_user_registry.append(unique_email)
    
    response = client.post(
        "/api/v1/auth/login",
        json={"email": unique_email, "password": "Test-Only-Passw0rd!"}
    )
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}

def test_create_client(client: TestClient, auth_headers):
    response = client.post(
        "/api/v1/clients/",
        json={
            "name": "Test Client",
            "email": CLIENT_EMAIL,
            "phone": "123-456-7890"
        },
        headers=auth_headers
    )
    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "Test Client"
    assert data["email"] == CLIENT_EMAIL

def test_get_clients(client: TestClient, auth_headers):
    # Create a client first
    client.post(
        "/api/v1/clients/",
        json={
            "name": "Test Client",
            "email": CLIENT_EMAIL
        },
        headers=auth_headers
    )
    
    response = client.get("/api/v1/clients/", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert CLIENT_EMAIL in [item["email"] for item in data["items"]]

def test_delete_client_with_invoices(client: TestClient, auth_headers):
    # Create a client
    client_response = client.post(
        "/api/v1/clients/",
        json={
            "name": "Test Client",
            "email": CLIENT_EMAIL
        },
        headers=auth_headers
    )
    client_id = client_response.json()["id"]
    
    # Create an invoice for the client
    client.post(
        "/api/v1/invoices/",
        json={
            "client_id": client_id,
            "amount": 100.0,
            "due_date": "2024-12-31",
            "items": [{"description": "Test item", "quantity": 1, "price": 100.0}]
        },
        headers=auth_headers
    )
    
    # Try to delete the client - should fail
    response = client.delete(f"/api/v1/clients/{client_id}", headers=auth_headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "CLIENT_HAS_INVOICES"

def test_delete_client_without_invoices(client: TestClient, auth_headers):
    # Create a client
    client_response = client.post(
        "/api/v1/clients/",
        json={
            "name": "Test Client",
            "email": CLIENT_EMAIL
        },
        headers=auth_headers
    )
    client_id = client_response.json()["id"]
    
    # Delete the client - should succeed
    response = client.delete(f"/api/v1/clients/{client_id}", headers=auth_headers)
    assert response.status_code == 204