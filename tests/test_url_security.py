import socket

import pytest

from app.services.url_security import (
    UnsafeURLError,
    validate_monitor_url,
)


def public_dns_result(ip="93.184.216.34"):
    return [
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            6,
            "",
            (ip, 443),
        )
    ]


def test_accepts_public_https_domain(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: public_dns_result(),
    )

    validate_monitor_url("https://example.com")


def test_rejects_localhost():
    with pytest.raises(UnsafeURLError):
        validate_monitor_url("http://localhost:8000")


def test_rejects_loopback_ip():
    with pytest.raises(UnsafeURLError):
        validate_monitor_url("http://127.0.0.1:8000")


def test_rejects_private_ip():
    with pytest.raises(UnsafeURLError):
        validate_monitor_url("http://192.168.1.10")


def test_rejects_private_dns_resolution(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: public_dns_result("10.0.0.5"),
    )

    with pytest.raises(UnsafeURLError):
        validate_monitor_url("https://example.com")


def test_rejects_mixed_public_and_private_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: (
            public_dns_result()
            + [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("192.168.1.10", 443),
                )
            ]
        ),
    )

    with pytest.raises(UnsafeURLError):
        validate_monitor_url("https://example.com")


def test_rejects_non_http_scheme():
    with pytest.raises(UnsafeURLError):
        validate_monitor_url("ftp://example.com")


def test_rejects_url_credentials():
    with pytest.raises(UnsafeURLError):
        validate_monitor_url("https://user:password@example.com")
