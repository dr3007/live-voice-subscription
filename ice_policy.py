"""Scoped ICE candidate policy for isolated worker calls.

Direct client mode advertises loopback, LAN/global IPv4, and globally routable
IPv6 host candidates; STUN supplies server-reflexive IPv4. Tailnet mode limits
client candidates to loopback/Tailscale. Signaling stays authenticated HTTP on
127.0.0.1; media is DTLS-SRTP keyed during that signaling's WebRTC exchange.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import ipaddress
import aioice.ice

_scope = ContextVar("native_voice_ice_scope", default=None)
_original = aioice.ice.get_host_addresses
_original_srflx = aioice.ice.server_reflexive_candidate
TAILNET = ipaddress.ip_network("100.64.0.0/10")
STUN_URL = "stun:stun.l.google.com:19302"


def _ip(value):
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def addresses(use_ipv4, use_ipv6):
    scope, mode = _scope.get() or (None, "direct")
    if scope is None:
        return _original(use_ipv4=use_ipv4, use_ipv6=use_ipv6)
    if scope == "client":
        ips = _original(use_ipv4=True, use_ipv6=True)
        result = ["127.0.0.1"]
        for text in ips:
            ip = _ip(text)
            if ip is None:
                continue
            if ip == ipaddress.ip_address("127.0.0.1"):
                continue
            if ip in TAILNET:
                if mode in {"direct", "tailnet"}:
                    result.append(text)
                continue
            if mode == "tailnet":
                continue
            if ip.is_unspecified or ip.is_link_local:
                continue
            if isinstance(ip, ipaddress.IPv6Address) and (ip.is_private or ip.is_loopback):
                continue
            result.append(text)
        return result
    ips = _original(use_ipv4=True, use_ipv6=False)
    return [text for text in ips if (ip := _ip(text)) is not None and ip not in TAILNET]


def stun_reachable(host):
    """Loopback and tailnet sockets can never reach a public STUN server. Asking
    from them only waits out aioice's 5 s gather timeout on every call."""
    ip = _ip(host)
    return ip is not None and not ip.is_loopback and ip not in TAILNET


async def server_reflexive_candidate(protocol, stun_server):
    if not stun_reachable(protocol.local_candidate.host):
        raise ConnectionError("stun_not_routable_from_host")
    return await _original_srflx(protocol, stun_server)


def install():
    aioice.ice.get_host_addresses = addresses
    aioice.ice.server_reflexive_candidate = server_reflexive_candidate


@contextmanager
def gather_scope(scope, mode="direct"):
    if scope == "client" and mode not in {"direct", "tailnet"}:
        raise ValueError("invalid_client_ice_mode")
    token = _scope.set((scope, mode))
    try:
        yield
    finally:
        _scope.reset(token)
