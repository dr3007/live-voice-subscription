"""Candidate policy for the isolated plugin worker, never Hermes's process.

Client media is restricted to loopback/Tailscale. Provider media uses the Mac's
IPv4 LAN address for outbound ICE. No public listening service or firewall rule
is created. Scope is a ContextVar so concurrent gathering cannot mix policies.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import ipaddress
import aioice.ice

_scope = ContextVar("native_voice_ice_scope", default=None)
_original = aioice.ice.get_host_addresses


def addresses(use_ipv4, use_ipv6):
    scope = _scope.get()
    if scope is None:
        return _original(use_ipv4=use_ipv4, use_ipv6=use_ipv6)
    ips = _original(use_ipv4=True, use_ipv6=False)
    tailnet = ipaddress.ip_network("100.64.0.0/10")
    if scope == "client":
        return ["127.0.0.1"] + [ip for ip in ips if ipaddress.ip_address(ip) in tailnet]
    return [ip for ip in ips if ipaddress.ip_address(ip) not in tailnet]


def install():
    aioice.ice.get_host_addresses = addresses


@contextmanager
def gather_scope(scope):
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)
