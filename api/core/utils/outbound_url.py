"""Validation of customer-supplied URLs that the server will call (webhooks).

A webhook URL is chosen by whoever configures it, so the server must refuse
targets that are not on the public internet: loopback, private networks,
link-local (cloud metadata at 169.254.169.254), internal service names, and
embedded credentials. Redirects are not followed by the senders, so a public
URL cannot bounce the request to an internal one.

The syntax check runs when a URL is saved; the DNS check runs on every send.
(A hostile DNS server could still answer differently between the check and the
connection; that window is accepted, the allow-list of public addresses plus
"no redirects, no response body returned" keeps the impact low.)

Deployments that really deliver to private hosts can opt in with
``OUTBOUND_WEBHOOKS_ALLOW_PRIVATE=true``.
"""
import asyncio
import ipaddress
import os
import socket
from typing import Optional
from urllib.parse import urlsplit

_ALLOWED_SCHEMES = ("https", "http")


def _allow_private() -> bool:
    return os.getenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "").strip().lower() in ("1", "true", "yes")


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop IPv6 zone id
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_webhook_url_syntax(url: Optional[str]) -> Optional[str]:
    """Reject URLs that can never be a valid public webhook. Returns the trimmed URL.

    Raises ValueError with a message that is safe to show to the caller.
    """
    if url is None or not url.strip():
        return None
    url = url.strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise ValueError("Webhook URL is not valid")
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError("Webhook URL must start with https:// (or http://)")
    if not host:
        raise ValueError("Webhook URL must include a host name")
    if parts.username or parts.password:
        raise ValueError("Webhook URL must not contain a user name or password")
    if _allow_private():
        return url

    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public(str(literal)):
            raise ValueError("Webhook URL must point to a public address")
        return url

    lowered = host.lower().rstrip(".")
    if "." not in lowered or lowered == "localhost" or lowered.endswith(
        (".localhost", ".local", ".internal", ".lan", ".intranet", ".home.arpa")
    ):
        raise ValueError("Webhook URL must point to a public host name")
    return url


def _check_resolved(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ValueError("Webhook host could not be resolved")
    addresses = {info[4][0] for info in infos}
    if not addresses or not all(_is_public(a) for a in addresses):
        raise ValueError("Webhook URL must point to a public address")


async def assert_public_webhook_url(url: str) -> str:
    """Full check used right before sending: syntax plus every resolved address."""
    checked = check_webhook_url_syntax(url)
    if not checked:
        raise ValueError("Webhook URL is empty")
    if not _allow_private():
        parts = urlsplit(checked)
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        await asyncio.to_thread(_check_resolved, parts.hostname, port)
    return checked
