"""The entity a target becomes on the bus, and when a new state is worth sending.

``binary_sensor.<id>``: ``s`` is ``on`` (reachable), ``off`` (not reachable) or ``unknown`` (no fresh result).
Attributes: ``friendly_name``, ``device_class`` (``connectivity``), ``group``, ``response_ms`` (reachable only) and
``detail`` (not reachable only, a coarse reason). ``lc`` is the time ``s`` last changed — the connector keeps it
stable while ``s`` stays the same.
"""

from __future__ import annotations

from typing import Any

ON, OFF, UNKNOWN = "on", "off", "unknown"
DEVICE_CLASS = "connectivity"
# A new response time is only worth a message when it moved by more than this (share and milliseconds).
RESPONSE_TOLERANCE_SHARE = 0.25
RESPONSE_TOLERANCE_MS = 25


def attributes(name: str, group: str, state: str, response_ms: int | None, detail: str | None) -> dict[str, Any]:
    attrs: dict[str, Any] = {"friendly_name": name, "device_class": DEVICE_CLASS, "group": group}
    if state == ON and response_ms is not None:
        attrs["response_ms"] = int(response_ms)
    if state == OFF and detail:
        attrs["detail"] = detail
    return attrs


def wire(state: str, attrs: dict[str, Any], lc: int) -> dict[str, Any]:
    return {"s": state, "a": attrs, "lc": lc}


def differs(old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """Whether ``new`` must be sent after ``old`` (the last state sent). ``lc`` follows ``s`` and needs no check."""
    if old is None or old["s"] != new["s"]:
        return True
    old_attrs, new_attrs = dict(old["a"]), dict(new["a"])
    old_ms, new_ms = old_attrs.pop("response_ms", None), new_attrs.pop("response_ms", None)
    if old_attrs != new_attrs or (old_ms is None) != (new_ms is None):
        return True
    if old_ms is None or new_ms is None:
        return False
    return abs(new_ms - old_ms) > max(RESPONSE_TOLERANCE_MS, RESPONSE_TOLERANCE_SHARE * old_ms)
