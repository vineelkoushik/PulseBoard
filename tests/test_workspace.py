
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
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


def test_admin_can_upgrade_workspace_to_pro(test_context):
    client, TestingSessionLocal = test_context
    admin = signup(client, "planadmin@example.com", "Plan Workspace")
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    response = client.post(
        "/workspace/plan",
        json={"plan": "pro"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == {
        "workspace_id": admin["workspace_id"],
        "plan": "pro",
    }

    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, admin["workspace_id"])
        assert workspace.plan == "pro"


def test_admin_can_downgrade_workspace_to_free(test_context):
    client, TestingSessionLocal = test_context
    admin = signup(client, "downgrade@example.com", "Downgrade Workspace")
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, admin["workspace_id"])
        workspace.plan = "pro"
        db.commit()

    response = client.post(
        "/workspace/plan",
        json={"plan": "free"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["plan"] == "free"

    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, admin["workspace_id"])
        assert workspace.plan == "free"


def test_member_cannot_change_workspace_plan(test_context):
    client, _ = test_context
    admin = signup(client, "owner@example.com", "Owner Workspace")
    member = signup(client, "member@example.com", "Member Workspace")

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

    response = client.post(
        "/workspace/plan",
        json={"plan": "pro"},
        headers=member_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"


def test_invalid_workspace_plan_is_rejected(test_context):
    client, _ = test_context
    admin = signup(client, "invalidplan@example.com", "Invalid Plan Workspace")
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    response = client.post(
        "/workspace/plan",
        json={"plan": "enterprise"},
        headers=headers,
    )

    assert response.status_code == 422


def test_workspace_plan_update_does_not_affect_other_workspace(test_context):
    client, TestingSessionLocal = test_context
    admin_one = signup(client, "first@example.com", "First Workspace")
    admin_two = signup(client, "second@example.com", "Second Workspace")

    token_one = login(client, admin_one["email"])
    headers_one = auth_headers(token_one, admin_one["workspace_id"])

    response = client.post(
        "/workspace/plan",
        json={"plan": "pro"},
        headers=headers_one,
    )

    assert response.status_code == 200

    with TestingSessionLocal() as db:
        first_workspace = db.get(Workspace, admin_one["workspace_id"])
        second_workspace = db.get(Workspace, admin_two["workspace_id"])

        assert first_workspace.plan == "pro"
        assert second_workspace.plan == "free"
