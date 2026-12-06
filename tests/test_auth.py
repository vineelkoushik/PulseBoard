import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.user import User
from app.models.workspace import Workspace
from app.models.membership import Membership
from app.deps import require_admin


@pytest.fixture
def client():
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
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()
def signup_user(client):
    return client.post(
        "/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "TestPass123",
            "workspace_name": "ABC Technologies",
        },
    )
def login_user(client):
    return client.post(
        "/auth/login",
        json={
            "email": "alice@example.com",
            "password": "TestPass123",
        },
    )
def test_successful_signup(client):
    response = signup_user(client)
    assert response.status_code == 201
    assert response.json()["email"] == "alice@example.com"
    assert response.json()["role"] == "admin"
def test_duplicate_email_signup(client):
    signup_user(client)

    response = signup_user(client)

    assert response.status_code == 409
    assert response.json()["detail"] == "Email already registered"


def test_successful_login(client):
    signup_user(client)

    response = login_user(client)

    assert response.status_code == 200
    assert "access_token" in response.json()
    assert response.json()["token_type"] == "bearer"


def test_login_with_wrong_password(client):
    signup_user(client)

    response = client.post(
        "/auth/login",
        json={
            "email": "alice@example.com",
            "password": "WrongPass123",
        },
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


def test_get_me_without_token(client):
    response = client.get("/auth/me")

    assert response.status_code == 401


def test_get_me_with_valid_token(client):
    signup_user(client)
    login_response = login_user(client)

    token = login_response.json()["access_token"]

    response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "user_id": 1,
        "email": "alice@example.com",
        "workspace_id": 1,
        "workspace_name": "ABC Technologies",
        "role": "admin",
    }


def test_member_cannot_access_admin_dependency():
    membership = Membership(
        user_id=1,
        workspace_id=1,
        role="member",
    )

    with pytest.raises(HTTPException) as exc_info:
        require_admin(membership)

    assert exc_info.value.status_code == 403


def test_admin_can_access_admin_dependency():
    membership = Membership(
        user_id=1,
        workspace_id=1,
        role="admin",
    )

    result = require_admin(membership)

    assert result.role == "admin"
