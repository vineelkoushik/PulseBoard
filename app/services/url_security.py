import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeURLError(ValueError):
    pass


def validate_monitor_url(url: str) -> None:
    try:
        parsed = urlsplit(str(url))
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("Invalid monitor URL") from exc

    if scheme not in {"http", "https"}:
        raise UnsafeURLError("Only HTTP and HTTPS URLs are allowed")

    if not hostname:
        raise UnsafeURLError("Monitor URL must contain a hostname")

    if parsed.username is not None or parsed.password is not None:
        raise UnsafeURLError("URLs containing credentials are not allowed")

    hostname = hostname.rstrip(".").lower()

    blocked_suffixes = (
        ".localhost",
        ".local",
        ".internal",
        ".lan",
        ".home.arpa",
    )

    if hostname == "localhost" or hostname.endswith(blocked_suffixes):
        raise UnsafeURLError("Local network hostnames are not allowed")

    try:
        address = ipaddress.ip_address(hostname)
        addresses = [address]
    except ValueError:
        try:
            records = socket.getaddrinfo(
                hostname,
                port or (443 if scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise UnsafeURLError("Monitor hostname could not be resolved") from exc

        addresses = []

        for record in records:
            try:
                addresses.append(ipaddress.ip_address(record[4][0]))
            except ValueError as exc:
                raise UnsafeURLError("Invalid IP address returned by DNS") from exc

    if not addresses:
        raise UnsafeURLError("Monitor hostname did not resolve to an IP address")

    if any(not address.is_global for address in addresses):
        raise UnsafeURLError("Monitor URL resolves to a non-public IP address")
