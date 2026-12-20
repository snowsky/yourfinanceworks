"""Validation of customer-supplied URLs that the server will call (webhooks).

A webhook URL is chosen by whoever configures it, so the server must refuse
targets that are not on the public internet: loopback, private networks,
link-local (cloud metadata at 169.254.169.254), internal service names, and
embedded credentials. Redirects are not followed by the senders, so a public
URL cannot bounce the request to an internal one.

The syntax check runs when a URL is saved. On every send the host name is
resolved once, every address must be public, and the connection is then PINNED
to exactly those addresses (``WebhookTarget``), so a DNS server that answers
differently a moment later cannot steer the request to an internal host.

Deployments that really deliver to private hosts can opt in with
``OUTBOUND_WEBHOOKS_ALLOW_PRIVATE=true``.
"""
import asyncio
import ipaddress
import os
import socket
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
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


def _resolve_public(host: str, port: int) -> Tuple[str, ...]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ValueError("Webhook host could not be resolved")
    addresses = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    if not addresses or not all(_is_public(a) for a in addresses):
        raise ValueError("Webhook URL must point to a public address")
    return tuple(addresses)


@dataclass(frozen=True)
class WebhookTarget:
    """A validated webhook URL plus the addresses it may connect to.

    ``addresses`` is empty when no pinning is needed or wanted (the host is an
    IP literal that was already checked, or private targets are allowed).
    """
    url: str
    host: str
    port: int
    addresses: Tuple[str, ...] = ()

    def aiohttp_connector(self):
        """An aiohttp connector that can only connect to the validated addresses."""
        if not self.addresses:
            return None
        import aiohttp
        from aiohttp.abc import AbstractResolver

        pinned = self.addresses
        host = self.host

        class _PinnedResolver(AbstractResolver):
            async def resolve(self, name, port=0, family=socket.AF_INET):
                results: List[Dict] = []
                for address in pinned:
                    results.append({
                        "hostname": host,
                        "host": address,
                        "port": port,
                        "family": socket.AF_INET6 if ":" in address else socket.AF_INET,
                        "proto": 0,
                        "flags": socket.AI_NUMERICHOST,
                    })
                return results

            async def close(self):
                return None

        return aiohttp.TCPConnector(resolver=_PinnedResolver())

    def httpx_request(self) -> Tuple[str, Dict[str, str], Dict[str, str]]:
        """(url, extra headers, extensions) that make httpx connect to a validated
        address while still sending the right Host header and verifying TLS
        against the original host name."""
        if not self.addresses:
            return self.url, {}, {}
        parts = urlsplit(self.url)
        address = self.addresses[0]
        ip_host = f"[{address}]" if ":" in address else address
        default_port = 443 if parts.scheme.lower() == "https" else 80
        netloc = ip_host if self.port == default_port else f"{ip_host}:{self.port}"
        url = parts._replace(netloc=netloc).geturl()
        host_header = self.host if self.port == default_port else f"{self.host}:{self.port}"
        return url, {"Host": host_header}, {"sni_hostname": self.host}


async def resolve_public_webhook_target(url: str) -> WebhookTarget:
    """Full check used right before sending: syntax plus every resolved address."""
    checked = check_webhook_url_syntax(url)
    if not checked:
        raise ValueError("Webhook URL is empty")
    parts = urlsplit(checked)
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    host = parts.hostname
    if _allow_private():
        return WebhookTarget(checked, host, port)
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return WebhookTarget(checked, host, port)  # literal address, already checked
    except ValueError:
        pass
    addresses = await asyncio.to_thread(_resolve_public, host, port)
    return WebhookTarget(checked, host, port, addresses)


async def assert_public_webhook_url(url: str) -> str:
    return (await resolve_public_webhook_target(url)).url
