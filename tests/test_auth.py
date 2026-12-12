
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.membership import Membership
from app.models.user import User
from app.deps import require_admin
from app.routers import auth as auth_router
from app.services.login_rate_limit import LoginRateLimitUnavailable


@pytest.fixture
def rate_limit_state(monkeypatch):
    state = {
        "email_counts": {},
        "ip_counts": {},
        "cleared_emails": [],
    }

    def get_retry_after(email, ip_address):
        email_count = state["email_counts"].get(email.lower(), 0)
        ip_count = state["ip_counts"].get(ip_address, 0)
        if email_count >= 5 or ip_count >= 5:
            return 900
        return None

    def record_failed_login(email, ip_address):
        if get_retry_after(email, ip_address) is not None:
            return 900
        normalized_email = email.lower()
        state["email_counts"][normalized_email] = (
            state["email_counts"].get(normalized_email, 0) + 1
        )
        state["ip_counts"][ip_address] = (
            state["ip_counts"].get(ip_address, 0) + 1
        )
        return None

    def clear_email_failures(email):
        normalized_email = email.lower()
        state["email_counts"].pop(normalized_email, None)
        state["cleared_emails"].append(normalized_email)

    monkeypatch.setattr(auth_router, "get_login_retry_after", get_retry_after)
    monkeypatch.setattr(auth_router, "record_failed_login", record_failed_login)
    monkeypatch.setattr(auth_router, "clear_email_failures", clear_email_failures)
    return state


@pytest.fixture
def client(rate_limit_state):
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


def test_successful_login(client, rate_limit_state):
    signup_user(client)
    response = login_user(client)
    assert response.status_code == 200
    assert "access_token" in response.json()
    assert response.json()["token_type"] == "bearer"
    assert "alice@example.com" in rate_limit_state["cleared_emails"]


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


def test_login_with_nonexistent_email_returns_same_error(client):
    signup_user(client)
    wrong_password_response = client.post(
        "/auth/login",
        json={
            "email": "alice@example.com",
            "password": "WrongPass123",
        },
    )
    nonexistent_email_response = client.post(
        "/auth/login",
        json={
            "email": "unknown@example.com",
            "password": "WrongPass123",
        },
    )
    assert nonexistent_email_response.status_code == wrong_password_response.status_code == 401
    assert nonexistent_email_response.json()["detail"] == wrong_password_response.json()["detail"]
    assert nonexistent_email_response.json()["detail"] == "Invalid email or password"


def test_sixth_failed_login_is_blocked(client):
    signup_user(client)
    for _ in range(5):
        response = client.post(
            "/auth/login",
            json={
                "email": "alice@example.com",
                "password": "WrongPass123",
            },
        )
        assert response.status_code == 401
    response = client.post(
        "/auth/login",
        json={
            "email": "alice@example.com",
            "password": "WrongPass123",
        },
    )
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_already_blocked_email_is_rejected(client, rate_limit_state):
    signup_user(client)
    rate_limit_state["email_counts"]["alice@example.com"] = 5
    response = login_user(client)
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_ip_limit_blocks_different_emails(client):
    for number in range(5):
        response = client.post(
            "/auth/login",
            json={
                "email": f"user{number}@example.com",
                "password": "WrongPass123",
            },
        )
        assert response.status_code == 401
    response = client.post(
        "/auth/login",
        json={
            "email": "another@example.com",
            "password": "WrongPass123",
        },
    )
    assert response.status_code == 429


def test_login_returns_503_when_redis_is_unavailable(client, monkeypatch):
    signup_user(client)

    def raise_redis_error(email, ip_address):
        raise LoginRateLimitUnavailable()

    monkeypatch.setattr(auth_router, "get_login_retry_after", raise_redis_error)
    response = login_user(client)
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Login protection is temporarily unavailable. Please try again."
    )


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
