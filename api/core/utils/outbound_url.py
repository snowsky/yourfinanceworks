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
import re
import socket
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

_ALLOWED_SCHEMES = ("https", "http")
# Name resolution gets its own short deadline so a stalled DNS server cannot
# hold a request (or the batch monitor loop) open.
RESOLVE_TIMEOUT_SECONDS = 5.0


def _allow_private() -> bool:
    return os.getenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "").strip().lower() in ("1", "true", "yes")


# IPv6 is accepted only inside global unicast space (2000::/3), and not inside the
# prefixes that embed or translate to an IPv4 address (6to4, Teredo, ...), which
# could land on 127.0.0.1 or 169.254.169.254 through a gateway or tunnel. Everything
# outside 2000::/3 (NAT64 64:ff9b::/96, IPv4-compatible ::/96, SIIT, ...) is refused.
# Nobody legitimately hosts a webhook in those ranges.
_GLOBAL_UNICAST_V6 = ipaddress.ip_network("2000::/3")
_TRANSLATION_NETWORKS = tuple(
    ipaddress.ip_network(n) for n in ("2002::/16", "2001::/32")
)


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop IPv6 zone id
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip not in _GLOBAL_UNICAST_V6 or any(ip in net for net in _TRANSLATION_NETWORKS):
            return False
    return ip.is_global and not ip.is_multicast


_HOST_LABEL = re.compile(r"^[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?$")


def _ascii_host(host: str) -> str:
    """ASCII (IDNA 2008) form of a host name, the same encoding httpx uses.

    ``bücher.de`` -> ``xn--bcher-kva.de``, ``faß.de`` -> ``xn--fa-hia.de``.
    Names that cannot be encoded strictly are refused, which also rejects look-alike
    spellings of IP addresses (fullwidth digits such as ``１２７.０.０.１``) that
    other parsers would turn into ``127.0.0.1``.
    DNS, the Host header, the TLS server name and every check below must all see this
    one form.
    """
    if host.isascii():
        return host.lower()
    import idna  # installed with httpx

    try:
        return idna.encode(host).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        raise ValueError("Webhook URL is not valid")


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
        port = parts.port  # raises ValueError on a bad port
    except ValueError:
        raise ValueError("Webhook URL is not valid")
    if port == 0:
        raise ValueError("Webhook URL is not valid")
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError("Webhook URL must start with https:// (or http://)")
    if not host:
        raise ValueError("Webhook URL must include a host name")
    if parts.username or parts.password:
        raise ValueError("Webhook URL must not contain a user name or password")
    ascii_host = _ascii_host(host)
    if ascii_host != host:
        # hand the clients the ASCII form so they cannot normalise it differently
        port = f":{parts.port}" if parts.port else ""
        url = parts._replace(netloc=f"{ascii_host}{port}").geturl()
        host = ascii_host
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
    # only plain host-name characters: no backslashes, spaces, '@' and the like that
    # different URL parsers would read differently
    if not all(_HOST_LABEL.match(label) for label in lowered.split(".")):
        raise ValueError("Webhook URL is not valid")
    if "." not in lowered or lowered == "localhost" or lowered.endswith(
        (".localhost", ".local", ".internal", ".lan", ".intranet", ".home.arpa")
    ):
        raise ValueError("Webhook URL must point to a public host name")
    return url


class WebhookUnresolvable(ValueError):
    """The host name could not be resolved right now (possibly temporary).

    A ValueError so callers that only care about "not usable" keep working, but
    separate so delivery code can retry it instead of treating it as a refusal.
    """


def _resolve_public(host: str, port: int) -> Tuple[str, ...]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise WebhookUnresolvable("Webhook host could not be resolved")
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

    def httpx_requests(self) -> List[Tuple[str, Dict[str, str], Dict[str, str]]]:
        """One (url, extra headers, extensions) per validated address, in order.

        Each makes httpx connect to that address while still sending the right
        Host header and verifying TLS against the original host name. The caller
        tries them in turn so an unreachable first address still falls back.
        """
        if not self.addresses:
            return [(self.url, {}, {})]
        parts = urlsplit(self.url)
        default_port = 443 if parts.scheme.lower() == "https" else 80
        host_header = self.host if self.port == default_port else f"{self.host}:{self.port}"
        requests = []
        for address in self.addresses:
            ip_host = f"[{address}]" if ":" in address else address
            netloc = ip_host if self.port == default_port else f"{ip_host}:{self.port}"
            requests.append((
                parts._replace(netloc=netloc).geturl(),
                {"Host": host_header},
                {"sni_hostname": self.host},
            ))
        return requests

    def httpx_request(self) -> Tuple[str, Dict[str, str], Dict[str, str]]:
        """The first of :meth:`httpx_requests`."""
        return self.httpx_requests()[0]


async def resolve_public_webhook_target(url: str) -> WebhookTarget:
    """Full check used right before sending: syntax plus every resolved address."""
    checked = check_webhook_url_syntax(url)
    if not checked:
        raise ValueError("Webhook URL is empty")
    parts = urlsplit(checked)
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    host = _ascii_host(parts.hostname)
    if _allow_private():
        return WebhookTarget(checked, host, port)
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public(str(literal)):
            raise ValueError("Webhook URL must point to a public address")
        return WebhookTarget(checked, host, port)
    try:
        addresses = await asyncio.wait_for(
            asyncio.to_thread(_resolve_public, host, port), RESOLVE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        raise WebhookUnresolvable("Webhook host could not be resolved in time")
    return WebhookTarget(checked, host, port, addresses)


def assert_public_host(host: str, port: int) -> None:
    """Raise ValueError unless ``host`` can only reach public addresses.

    For callers that do their own connecting and cannot pin the connection (for
    example ``git clone``), so this is a best-effort check made just before.
    Private targets are allowed when ``OUTBOUND_WEBHOOKS_ALLOW_PRIVATE`` is set.
    """
    if _allow_private():
        return
    host = _ascii_host(host)
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public(str(literal)):
            raise ValueError("Host must be a public address")
        return
    _resolve_public(host, port)


async def assert_public_webhook_url(url: str) -> str:
    return (await resolve_public_webhook_target(url)).url
