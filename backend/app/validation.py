"""Shared input validation helpers."""
import ipaddress
import socket
from urllib.parse import urlparse

from .config import settings


def validate_webhook_url(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("webhook URL must be a valid http(s) URL")
    if parsed.username or parsed.password:
        raise ValueError("webhook URL must not contain credentials")
    host = parsed.hostname.lower()
    insecure_local = host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")
    try:
        ip = ipaddress.ip_address(host)
        private_ip = ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
    except ValueError:
        private_ip = False
    if settings.environment == "production":
        if parsed.scheme != "https":
            raise ValueError("production webhook URLs must use HTTPS")
        resolved_private = False
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            for family, _, _, _, sockaddr in infos:
                ip = ipaddress.ip_address(sockaddr[0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
                    resolved_private = True
                    break
        except (socket.gaierror, OSError, ValueError):
            # Unresolvable destinations cannot be used for SSRF; delivery retries will fail safely.
            pass
        if insecure_local or private_ip or resolved_private:
            raise ValueError("webhook URL must not target local or private network addresses")
    return url
