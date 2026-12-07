"""One online check: a single plain ``GET``, answered with "reachable or not" and a coarse reason.

This is the code that requests an administrator-entered URL, so what it does *not* do matters:

* GET only, no body, no cookies, no authorization, no proxy from the environment, no custom headers (``Host`` and a
  fixed ``User-Agent`` are all there is);
* it never follows a redirect: a 3xx answer is "reachable" and the ``Location`` is never read;
* it reads the status line and nothing else: no header and no body byte after it is looked at;
* the host is resolved, every address is checked (``netguard``) and the connection goes to the checked address;
* the whole check, name resolution included, has one deadline; nothing blocks the event loop (asyncio streams).

The result carries only a coarse ``detail`` (``timeout``, ``refused``, ``dns``, ``tls``, ``http_5xx``, ``blocked``,
``protocol``, ``error``) — never an answer text, a header, an address or the URL.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import re
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..model import limits
from ..model.urls import AddressRefused, UrlError, normalize_target_url
from .netguard import ResolveFailed, Resolver, resolve_checked, system_resolver

USER_AGENT = "lyndrix-connector-checks"
_STATUS_RE = re.compile(rb"^HTTP/1\.[01] ([1-5][0-9]{2})(?: |$)")


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    ms: int | None = None
    detail: str | None = None


class _Failure(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@functools.cache
def _tls_context(verify: bool) -> ssl.SSLContext:
    """One context per mode, built once: loading the system trust store is disk work that must not happen on
    every check. Without verification there is nothing to load."""
    if verify:
        return ssl.create_default_context()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _request_bytes(parts, host_header: str) -> bytes:
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return (
        f"GET {target} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: {USER_AGENT}\r\nAccept: */*\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")


async def _status_of(address: str, port: int, parts, verify_tls: bool) -> int:
    https = parts.scheme == "https"
    context = await asyncio.to_thread(_tls_context, verify_tls) if https else None  # first call reads the trust store
    reader, writer = await asyncio.open_connection(
        address,
        port,
        ssl=context,
        server_hostname=parts.hostname if https else None,
        limit=limits.MAX_STATUS_LINE,
    )
    try:
        writer.write(_request_bytes(parts, parts.netloc))
        await writer.drain()
        try:
            line = await reader.readline()
        except (ValueError, asyncio.LimitOverrunError):
            raise _Failure("protocol") from None
        match = _STATUS_RE.match(line)
        if match is None:
            raise _Failure("protocol")
        return int(match.group(1))
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(writer.wait_closed(), 0.5)


async def _check(url: str, verify_tls: bool, resolver: Resolver, timeout: float) -> int:
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = await resolve_checked(parts.hostname or "", port, resolver, timeout=timeout)
    last = "error"
    for address in addresses:
        try:
            return await _status_of(address, port, parts, verify_tls)
        except ConnectionRefusedError:
            last = "refused"
        except (ssl.SSLError, TimeoutError, _Failure):
            raise
        except OSError:
            last = "error"
    raise _Failure(last)


async def probe(
    url: str,
    verify_tls: bool,
    *,
    resolver: Resolver = system_resolver,
    timeout: float = limits.PROBE_TIMEOUT_SECONDS,
) -> ProbeResult:
    """Check ``url`` once. Never raises (apart from cancellation)."""
    started = time.monotonic()
    try:
        url = normalize_target_url(url)  # again: a stored row is not trusted to be what was validated
        async with asyncio.timeout(timeout):
            status = await _check(url, verify_tls, resolver, timeout)
    except AddressRefused:
        return ProbeResult(False, detail="blocked")
    except UrlError:
        return ProbeResult(False, detail="error")
    except ResolveFailed:
        return ProbeResult(False, detail="dns")
    except TimeoutError:
        return ProbeResult(False, detail="timeout")
    except ssl.SSLError:
        return ProbeResult(False, detail="tls")
    except _Failure as failure:
        return ProbeResult(False, detail=failure.detail)
    except OSError:
        return ProbeResult(False, detail="error")
    millis = int((time.monotonic() - started) * 1000)
    if status >= 500:
        return ProbeResult(False, detail="http_5xx")
    return ProbeResult(True, ms=millis)
