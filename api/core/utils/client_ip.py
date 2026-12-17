"""Client IP resolution and IP allow-list matching for API-key authentication.

X-Forwarded-For is client-controlled, so it is only honoured when the direct peer is a
trusted reverse proxy (TRUSTED_PROXY_CIDRS, loopback-only by default). The chain is walked
right-to-left, skipping trusted proxies; the first untrusted hop is the client. The
leftmost (client-supplied) entry is never preferred.
"""

import ipaddress
import logging
from functools import lru_cache
from typing import Iterable, Optional, Tuple, Union

from fastapi import Request

logger = logging.getLogger(__name__)

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]
IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


def _parse_ip(value: Optional[str]) -> Optional[IPAddress]:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def parse_network(entry: str) -> IPNetwork:
    """Parse an IP or CIDR (raises ValueError when invalid)."""
    return ipaddress.ip_network(entry.strip(), strict=False)


@lru_cache(maxsize=8)
def _trusted_networks(raw: str) -> Tuple[IPNetwork, ...]:
    networks = []
    for entry in raw.split(","):
        if not entry.strip():
            continue
        try:
            networks.append(parse_network(entry))
        except ValueError:
            logger.warning(f"Ignoring invalid TRUSTED_PROXY_CIDRS entry: {entry!r}")
    return tuple(networks)


def _trusted_proxy_cidrs() -> str:
    from config import config

    return config.TRUSTED_PROXY_CIDRS


def _is_trusted(ip: IPAddress, networks: Iterable[IPNetwork]) -> bool:
    return any(ip in net for net in networks)


def get_client_ip(request: Request) -> str:
    """The client's IP, honouring X-Forwarded-For only from trusted proxies."""
    peer = request.client.host if request.client else None
    peer_ip = _parse_ip(peer)
    if peer_ip is None:
        return peer or "unknown"

    networks = _trusted_networks(_trusted_proxy_cidrs())
    if not _is_trusted(peer_ip, networks):
        return str(peer_ip)

    forwarded = request.headers.get("X-Forwarded-For", "")
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    last_trusted_hop = None
    for hop in reversed(hops):
        hop_ip = _parse_ip(hop)
        if hop_ip is None:
            # Malformed entry: stop trusting the chain at this point.
            break
        if not _is_trusted(hop_ip, networks):
            return str(hop_ip)
        if last_trusted_hop is None:
            last_trusted_hop = hop_ip
    # Every parsed hop is a trusted proxy (or no usable header): use the hop our nearest
    # proxy appended (rightmost), never a client-supplied entry further left; else the peer.
    return str(last_trusted_hop or peer_ip)


def ip_in_allowlist(client_ip: str, allowlist: Optional[Iterable[str]]) -> bool:
    """True when the allow-list is empty, or client_ip matches an IP/CIDR entry."""
    entries = [e for e in (allowlist or []) if isinstance(e, str) and e.strip()]
    if not entries:
        return True
    ip = _parse_ip(client_ip)
    if ip is None:
        return False
    for entry in entries:
        try:
            if ip in parse_network(entry):
                return True
        except ValueError:
            continue
    return False


def validate_allowlist(entries: Optional[Iterable[str]]) -> Optional[list]:
    """Normalise an IP allow-list; raises ValueError naming the first invalid entry."""
    if entries is None:
        return None
    normalised = []
    for entry in entries:
        try:
            normalised.append(str(parse_network(entry)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError(f"Invalid IP address or CIDR range: {entry!r}")
    return normalised
