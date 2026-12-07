"""The address of a probe target, as an administrator enters it.

The server requests this URL, so it is validated hard: ``http``/``https`` only, a host, no credentials, no
fragment, printable ASCII only (so nothing can smuggle a line break into the request), a length cap.

What is *not* restricted: private ranges and loopback. Checking internal servers is the purpose of this
connector, so an administrator with ``targets.manage`` can make the server request any internal address. Only the
addresses that are never a monitoring target and that carry cloud metadata services are refused:
link-local (``169.254.0.0/16``, ``fe80::/10``) and the unspecified address. ``forbidden_address`` is the one place
that decides; it is applied to what a name *resolves to*, at save time and again before every probe.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from . import limits

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$")


class UrlError(ValueError):
    """The URL is not acceptable. The message is safe to show."""


class AddressRefused(UrlError):
    """The URL points (directly or through DNS) at an address the connector never requests."""


def forbidden_address(address: str) -> str | None:
    """Why ``address`` must never be requested (``link_local``, ``unspecified``), or ``None``."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return "invalid"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # ::ffff:169.254.169.254 is the same host
    if ip.is_link_local:
        return "link_local"
    if ip.is_unspecified:
        return "unspecified"
    return None


def ip_literal(host: str) -> str | None:
    """``host`` if it is an IP address in the usual notation, else ``None``."""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def normalize_target_url(value: object) -> str:
    """Validate and return the address (surrounding spaces removed, nothing else changed). Raises ``UrlError``."""
    if not isinstance(value, str) or not value.strip():
        raise UrlError("the address is required")
    url = value.strip()
    if len(url) > limits.MAX_URL:
        raise UrlError(f"the address is longer than {limits.MAX_URL} characters")
    if any(not 0x21 <= ord(ch) <= 0x7E for ch in url):
        raise UrlError("the address must be printable ASCII without spaces (write internationalised names as xn--)")
    if "\\" in url:
        raise UrlError("the address must not contain a backslash")
    try:
        parts = urlsplit(url)
        port = parts.port  # raises ValueError for a malformed port
    except ValueError:
        raise UrlError("the address is malformed") from None
    if parts.scheme not in ("http", "https"):
        raise UrlError("the address must start with http:// or https://")
    host = parts.hostname
    if not host:
        raise UrlError("the address has no host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise UrlError("the address must not contain credentials")
    if parts.fragment or "#" in url:
        raise UrlError("the address must not contain a fragment")
    if port == 0:
        raise UrlError("the port is invalid")
    literal = ip_literal(host)
    if literal is None and not _HOSTNAME_RE.fullmatch(host):
        raise UrlError("the host name is malformed")
    if literal is not None and forbidden_address(literal):
        raise AddressRefused("the address points at an address that is never requested (link-local or unspecified)")
    return url
