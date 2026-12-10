
import pytest
from app.routers import auth as auth_router


@pytest.fixture(autouse=True)
def mock_login_rate_limit(monkeypatch):
    state = {
        "email_counts": {},
        "ip_counts": {},
    }

    limit = 5

    def get_login_retry_after(email, ip_address):
        email_count = state["email_counts"].get(email.strip().lower(), 0)
        ip_count = state["ip_counts"].get(ip_address, 0)

        if email_count >= limit or ip_count >= limit:
            return 900

        return None

    def record_failed_login(email, ip_address):
        if get_login_retry_after(email, ip_address) is not None:
            return 900

        normalized_email = email.strip().lower()

        state["email_counts"][normalized_email] = (
            state["email_counts"].get(normalized_email, 0) + 1
        )
        state["ip_counts"][ip_address] = (
            state["ip_counts"].get(ip_address, 0) + 1
        )

        return None

    def clear_email_failures(email):
        state["email_counts"].pop(email.strip().lower(), None)

    monkeypatch.setattr(
        auth_router,
        "get_login_retry_after",
        get_login_retry_after,
    )
    monkeypatch.setattr(
        auth_router,
        "record_failed_login",
        record_failed_login,
    )
    monkeypatch.setattr(
        auth_router,
        "clear_email_failures",
        clear_email_failures,
    )

    return state
