
import httpx
from app.services import checker


def mock_http_client(monkeypatch, status_code=200, error=None, captured=None):
    monkeypatch.setattr(checker, "validate_monitor_url", lambda url: None)

    class FakeClient:
        def __init__(self, timeout, follow_redirects):
            self.timeout = timeout
            self.follow_redirects = follow_redirects
            if captured is not None:
                captured["timeout"] = timeout
                captured["follow_redirects"] = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def request(self, method, url):
            if error is not None:
                raise error
            return type(
                "FakeResponse",
                (),
                {"status_code": status_code},
            )()

    monkeypatch.setattr(checker.httpx, "Client", FakeClient)


def test_expected_status_returns_success(monkeypatch):
    mock_http_client(monkeypatch, status_code=200)
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is True
    assert result[1] == 200
    assert result[2] >= 0
    assert result[3] is None


def test_unexpected_status_returns_failure(monkeypatch):
    mock_http_client(monkeypatch, status_code=503)
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is False
    assert result[1] == 503
    assert result[2] >= 0
    assert result[3] == "Expected HTTP 200, received 503"


def test_server_error_returns_failure(monkeypatch):
    mock_http_client(monkeypatch, status_code=500)
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is False
    assert result[1] == 500
    assert "received 500" in result[3]


def test_timeout_returns_failure(monkeypatch):
    mock_http_client(
        monkeypatch,
        error=httpx.ReadTimeout("Request timed out"),
    )
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is False
    assert result[1] is None
    assert result[2] >= 0
    assert "timed out after 5 seconds" in result[3]


def test_connection_error_returns_failure(monkeypatch):
    mock_http_client(
        monkeypatch,
        error=httpx.ConnectError("Connection refused"),
    )
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is False
    assert result[1] is None
    assert result[2] >= 0
    assert "Connection refused" in result[3]


def test_unsafe_url_returns_failure_without_http_request(monkeypatch):
    def reject_url(url):
        raise checker.UnsafeURLError(
            "Local network hostnames are not allowed"
        )

    monkeypatch.setattr(checker, "validate_monitor_url", reject_url)

    def unexpected_client(*args, **kwargs):
        raise AssertionError(
            "HTTP client must not be created for unsafe URLs"
        )

    monkeypatch.setattr(checker.httpx, "Client", unexpected_client)
    result = checker.perform_check(
        url="http://localhost:8000",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is False
    assert result[1] is None
    assert "Local network hostnames" in result[3]


def test_checker_disables_redirects(monkeypatch):
    captured = {}
    mock_http_client(
        monkeypatch,
        status_code=200,
        captured=captured,
    )
    result = checker.perform_check(
        url="https://example.com/",
        method="GET",
        timeout_seconds=5,
        expected_status=200,
    )
    assert result[0] is True
    assert captured["follow_redirects"] is False
    assert captured["timeout"] == 5
