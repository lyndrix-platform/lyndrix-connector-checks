"""Name resolution with the address guard: what a target's host resolves to is checked, not what it is called.

The resolver is injectable (tests map names to local addresses and change the answer between two calls, which is
what a DNS rebinding attack does). The addresses returned by ``resolve_checked`` are the ones the probe connects
to, so there is no second lookup between the check and the connection.
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable

from ..model.urls import AddressRefused, forbidden_address, ip_literal

Resolver = Callable[[str, int], Awaitable[list[str]]]


class ResolveFailed(Exception):
    """The host name does not resolve (or the lookup took too long)."""


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: dict[str, None] = {}
    for info in infos:
        seen.setdefault(str(info[4][0]).split("%", 1)[0], None)
    return list(seen)


async def resolve_checked(host: str, port: int, resolver: Resolver, *, timeout: float) -> list[str]:
    """The addresses of ``host``, all of them allowed. Raises ``AddressRefused`` when *any* address is forbidden
    (a name that resolves to a metadata address once can do it again), ``ResolveFailed`` when there is none."""
    literal = ip_literal(host)
    if literal is not None:
        addresses = [literal]
    else:
        try:
            addresses = await asyncio.wait_for(resolver(host, port), timeout)
        except (OSError, TimeoutError):
            raise ResolveFailed from None
    if not addresses:
        raise ResolveFailed
    for address in addresses:
        if forbidden_address(address):
            raise AddressRefused("the host resolves to an address that is never requested (link-local or unspecified)")
    return addresses
