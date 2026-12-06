
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.monitor import Monitor
from app.models.workspace import Workspace

@pytest.fixture
def test_context():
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

def monitor_data(name="Test Monitor", interval=60):
    return {
        "name": name,
        "url": "https://example.com/",
        "method": "GET",
        "interval_seconds": interval,
        "timeout_seconds": 10,
        "expected_status": 200,
    }

def create_monitor(client, headers, name="Test Monitor", interval=60):
    return client.post(
        "/monitors",
        json=monitor_data(name, interval),
        headers=headers,
    )

def test_monitor_crud(test_context):
    client, _ = test_context
    user = signup(client, "admin@example.com", "Admin Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    list_response = client.get("/monitors", headers=headers)
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1

    get_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert get_response.status_code == 200

    update_response = client.patch(
        f"/monitors/{monitor_id}",
        json={"name": "Updated Monitor"},
        headers=headers,
    )
    assert update_response.status_code == 200
    assert update_response.json()["name"] == "Updated Monitor"

    delete_response = client.delete(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert delete_response.status_code == 204

    missing_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert missing_response.status_code == 404

def test_free_plan_monitor_limit(test_context):
    client, _ = test_context
    user = signup(client, "free@example.com", "Free Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    for number in range(1, 4):
        response = create_monitor(
            client,
            headers,
            name=f"Free Monitor {number}",
        )
        assert response.status_code == 201

    response = create_monitor(
        client,
        headers,
        name="Free Monitor 4",
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Monitor limit reached for your plan"

def test_free_plan_minimum_interval(test_context):
    client, _ = test_context
    user = signup(client, "interval@example.com", "Interval Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    response = create_monitor(
        client,
        headers,
        name="Fast Monitor",
        interval=30,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Minimum interval for free plan is 60 seconds"

def test_pro_plan_limits(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "pro@example.com", "Pro Workspace")

    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, user["workspace_id"])
        workspace.plan = "pro"
        db.commit()

    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    first_response = create_monitor(
        client,
        headers,
        name="Pro Monitor 1",
        interval=30,
    )
    assert first_response.status_code == 201

    for number in range(2, 21):
        response = create_monitor(
            client,
            headers,
            name=f"Pro Monitor {number}",
            interval=30,
        )
        assert response.status_code == 201

    response = create_monitor(
        client,
        headers,
        name="Pro Monitor 21",
        interval=30,
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Monitor limit reached for your plan"

def test_workspace_member_permissions_and_selection(test_context):
    client, _ = test_context
    admin = signup(client, "workspaceadmin@example.com", "Main Workspace")
    member = signup(client, "workspacemember@example.com", "Member Workspace")

    admin_token = login(client, admin["email"])
    member_token = login(client, member["email"])

    admin_headers = auth_headers(admin_token, admin["workspace_id"])
    member_headers = auth_headers(member_token, admin["workspace_id"])

    invite_response = client.post(
        "/workspace/members",
        json={"email": member["email"]},
        headers=admin_headers,
    )
    assert invite_response.status_code == 201
    assert invite_response.json()["role"] == "member"

    duplicate_response = client.post(
        "/workspace/members",
        json={"email": member["email"]},
        headers=admin_headers,
    )
    assert duplicate_response.status_code == 409

    create_response = create_monitor(client, admin_headers)
    assert create_response.status_code == 201

    list_response = client.get("/monitors", headers=member_headers)
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1

    member_create_response = create_monitor(
        client,
        member_headers,
        name="Member Monitor",
    )
    assert member_create_response.status_code == 403

    missing_header_response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert missing_header_response.status_code == 400
    assert missing_header_response.json()["detail"] == "X-Workspace-ID header is required"

    own_workspace_headers = auth_headers(
        member_token,
        member["workspace_id"],
    )
    own_workspace_response = client.get(
        "/auth/me",
        headers=own_workspace_headers,
    )
    assert own_workspace_response.status_code == 200
    assert own_workspace_response.json()["role"] == "admin"

    invalid_workspace_response = client.get(
        "/auth/me",
        headers=auth_headers(member_token, 999),
    )
    assert invalid_workspace_response.status_code == 403

def test_tenant_isolation(test_context):
    client, _ = test_context
    admin_one = signup(client, "tenant1@example.com", "Tenant One")
    admin_two = signup(client, "tenant2@example.com", "Tenant Two")

    token_one = login(client, admin_one["email"])
    token_two = login(client, admin_two["email"])

    headers_one = auth_headers(token_one, admin_one["workspace_id"])
    headers_two = auth_headers(token_two, admin_two["workspace_id"])

    create_response = create_monitor(client, headers_one)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    get_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers_two,
    )
    assert get_response.status_code == 404

    update_response = client.patch(
        f"/monitors/{monitor_id}",
        json={"name": "Unauthorized Update"},
        headers=headers_two,
    )
    assert update_response.status_code == 404

    delete_response = client.delete(
        f"/monitors/{monitor_id}",
        headers=headers_two,
    )
    assert delete_response.status_code == 404

    list_response = client.get("/monitors", headers=headers_two)
    assert list_response.status_code == 200
    assert list_response.json() == []
