
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.incident import Incident
from app.models.monitor import Monitor
from app.models.workspace import Workspace

@pytest.fixture
def test_context(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )
    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSessionLocal
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()

def signup(client, email, workspace_name):
    response = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": "TestPass123",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201
    return response.json()

def login(client, email):
    response = client.post(
        "/auth/login",
        json={
            "email": email,
            "password": "TestPass123",
        },
    )
    assert response.status_code == 200
    return response.json()["access_token"]

def auth_headers(token, workspace_id):
    return {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": str(workspace_id),
    }

def create_incident(client, headers, TestingSessionLocal, name, resolved=False):
    monitor_response = client.post(
        "/monitors",
        json={
            "name": name,
            "url": "https://example.com/",
            "method": "GET",
            "interval_seconds": 60,
            "timeout_seconds": 10,
            "expected_status": 200,
        },
        headers=headers,
    )
    assert monitor_response.status_code == 201
    monitor_id = monitor_response.json()["id"]
    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        incident = Incident(
            workspace_id=monitor.workspace_id,
            monitor_id=monitor.id,
            started_at=datetime.now(timezone.utc),
            resolved_at=datetime.now(timezone.utc) if resolved else None,
            last_error="Connection refused",
        )
        db.add(incident)
        db.commit()
        db.refresh(incident)
        return incident.id

def test_list_incidents_and_status_filters(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "incidents@example.com", "Incident Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])
    create_incident(client, headers, TestingSessionLocal, "Open Monitor")
    create_incident(
        client,
        headers,
        TestingSessionLocal,
        "Resolved Monitor",
        resolved=True,
    )
    all_response = client.get("/incidents", headers=headers)
    open_response = client.get("/incidents?status=open", headers=headers)
    resolved_response = client.get("/incidents?status=resolved", headers=headers)
    assert all_response.status_code == 200
    assert open_response.status_code == 200
    assert resolved_response.status_code == 200
    assert all_response.json()["total"] == 2
    assert len(all_response.json()["incidents"]) == 2
    assert open_response.json()["total"] == 1
    assert open_response.json()["incidents"][0]["resolved_at"] is None
    assert resolved_response.json()["total"] == 1
    assert resolved_response.json()["incidents"][0]["resolved_at"] is not None

def test_incident_list_pagination(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "incidentpages@example.com", "Incident Pages")
    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, user["workspace_id"])
        workspace.plan = "pro"
        db.commit()
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])
    for number in range(5):
        create_incident(
            client,
            headers,
            TestingSessionLocal,
            f"Monitor {number}",
        )
    first_response = client.get(
        "/incidents?limit=2&offset=0",
        headers=headers,
    )
    second_response = client.get(
        "/incidents?limit=2&offset=2",
        headers=headers,
    )
    assert first_response.status_code == 200
    assert second_response.status_code == 200
    first_data = first_response.json()
    second_data = second_response.json()
    assert first_data["total"] == 5
    assert second_data["total"] == 5
    assert first_data["limit"] == 2
    assert second_data["offset"] == 2
    assert len(first_data["incidents"]) == 2
    assert len(second_data["incidents"]) == 2
    first_ids = {item["id"] for item in first_data["incidents"]}
    second_ids = {item["id"] for item in second_data["incidents"]}
    assert first_ids.isdisjoint(second_ids)

def test_get_incident(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "incidentdetail@example.com", "Incident Detail")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])
    incident_id = create_incident(
        client,
        headers,
        TestingSessionLocal,
        "Detail Monitor",
    )
    response = client.get(
        f"/incidents/{incident_id}",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["id"] == incident_id
    assert response.json()["last_error"] == "Connection refused"

def test_incident_tenant_isolation(test_context):
    client, TestingSessionLocal = test_context
    user_one = signup(client, "incidenttenant1@example.com", "Incident Tenant One")
    user_two = signup(client, "incidenttenant2@example.com", "Incident Tenant Two")
    token_one = login(client, user_one["email"])
    token_two = login(client, user_two["email"])
    headers_one = auth_headers(token_one, user_one["workspace_id"])
    headers_two = auth_headers(token_two, user_two["workspace_id"])
    incident_id = create_incident(
        client,
        headers_one,
        TestingSessionLocal,
        "Private Monitor",
    )
    list_response = client.get("/incidents", headers=headers_two)
    detail_response = client.get(
        f"/incidents/{incident_id}",
        headers=headers_two,
    )
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 0
    assert list_response.json()["incidents"] == []
    assert detail_response.status_code == 404
    assert detail_response.json()["detail"] == "Incident not found"

def test_incident_not_found(test_context):
    client, _ = test_context
    user = signup(client, "incidentmissing@example.com", "Missing Incident")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])
    response = client.get("/incidents/99999", headers=headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "Incident not found"

def test_incident_query_validation(test_context):
    client, _ = test_context
    user = signup(client, "incidentvalidation@example.com", "Incident Validation")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])
    invalid_status = client.get(
        "/incidents?status=invalid",
        headers=headers,
    )
    invalid_limit = client.get(
        "/incidents?limit=101",
        headers=headers,
    )
    invalid_offset = client.get(
        "/incidents?offset=-1",
        headers=headers,
    )
    assert invalid_status.status_code == 422
    assert invalid_limit.status_code == 422
    assert invalid_offset.status_code == 422
