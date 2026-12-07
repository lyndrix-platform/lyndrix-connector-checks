"""The probe targets: validation, storage, and the views the routes return.

Targets live here, in the connector, and nowhere else: a dashboard only names ``checks/binary_sensor.<id>`` and
never sees (or sets) an address. Writing needs ``targets.manage`` (checked in the route); every URL is validated
and its host resolved against the address guard before it is stored.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

from core.api import get_logger

from ..model import limits
from ..model.urls import AddressRefused, UrlError, normalize_target_url
from . import repository
from .netguard import ResolveFailed, Resolver, resolve_checked, system_resolver
from .probe import ProbeResult, probe
from .repository import CapReached, TargetRecord

log = get_logger("Plugin:ConnectorChecks:Targets")

_FIELDS = frozenset({"name", "url", "group", "verify_tls"})
_TEST_FIELDS = frozenset({"url", "verify_tls"})


class TargetError(Exception):
    """A target operation failed. ``code``/``message``/``field`` are the contract's error body."""

    def __init__(self, code: str, message: str, status: int = 422, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.field = field

    def body(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field:
            error["field"] = self.field
        return {"error": error}


ChangeListener = Callable[[], Awaitable[None]]


def check_id(value: Any) -> str:
    if not isinstance(value, str) or not limits.TARGET_ID_RE.fullmatch(value):
        raise TargetError(
            "invalid_id", "the target id is 1-48 characters of a-z, 0-9 and _, starting with a letter", field="id"
        )
    return value


def _text(value: Any, field: str, max_length: int, *, required: bool) -> str:
    if not isinstance(value, str):
        raise TargetError("invalid_field", f"{field} must be text", field=field)
    text = value.strip()
    if required and not text:
        raise TargetError("invalid_field", f"{field} must not be empty", field=field)
    if len(text) > max_length:
        raise TargetError("invalid_field", f"{field} is longer than {max_length} characters", field=field)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise TargetError("invalid_field", f"{field} must not contain control characters", field=field)
    return text


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TargetError("invalid_field", f"{field} must be true or false", field=field)
    return value


def _only(body: Any, allowed: frozenset[str]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise TargetError("invalid_body", "the request body must be a JSON object")
    for key in body:
        if key not in allowed:
            raise TargetError("invalid_field", f"unknown field {str(key)[:40]!r}", field=str(key)[:40])
    return body


class TargetService:
    def __init__(self, resolver: Resolver = system_resolver) -> None:
        self.resolver = resolver
        self._listeners: list[ChangeListener] = []

    def on_change(self, listener: ChangeListener) -> None:
        self._listeners.append(listener)

    async def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                await listener()
            except Exception as exc:  # the change is stored; a listener must not turn it into an error
                log.warning(f"a change listener failed ({type(exc).__name__})")

    # ── Reads ────────────────────────────────────────────────────────────────

    async def records(self) -> list[TargetRecord]:
        return await asyncio.to_thread(repository.list_targets)

    async def list_views(self, *, manage: bool) -> list[dict[str, Any]]:
        """Everyone signed in sees id, name and group; the address and the rest come with ``targets.manage``."""
        views: list[dict[str, Any]] = []
        for record in await self.records():
            view: dict[str, Any] = {"id": record.id, "name": record.name, "group": record.group}
            if manage:
                view.update(
                    url=record.url,
                    verify_tls=record.verify_tls,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                )
            views.append(view)
        return views

    # ── Address check ────────────────────────────────────────────────────────

    async def check_address(self, value: Any) -> str:
        """Validate the URL and refuse a host that resolves to a forbidden address. A name that does not resolve
        (yet) is accepted: the probe reports it as ``dns``."""
        try:
            url = normalize_target_url(value)
        except AddressRefused as exc:
            raise TargetError("address_refused", str(exc), field="url") from None
        except UrlError as exc:
            raise TargetError("invalid_url", str(exc), field="url") from None
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            await resolve_checked(
                parts.hostname or "", port, self.resolver, timeout=limits.ADDRESS_CHECK_TIMEOUT_SECONDS
            )
        except AddressRefused as exc:
            raise TargetError("address_refused", str(exc), field="url") from None
        except ResolveFailed:
            pass
        return url

    # ── Writes ───────────────────────────────────────────────────────────────

    async def put(self, target_id: str, body: Any) -> tuple[bool, dict[str, Any]]:
        """Create or change one target. A new target needs ``name`` and ``url``; on a change, fields left out
        keep their value. Returns (created, view)."""
        check_id(target_id)
        fields = _only(body, _FIELDS)
        existing = await asyncio.to_thread(repository.get_target, target_id)
        if existing is None:
            for required in ("name", "url"):
                if required not in fields:
                    raise TargetError("invalid_field", f"{required} is required", field=required)
        clean: dict[str, Any] = {}
        if "name" in fields:
            clean["name"] = _text(fields["name"], "name", limits.MAX_NAME, required=True)
        if "group" in fields:
            clean["group"] = _text(fields["group"], "group", limits.MAX_GROUP, required=False)
        if "verify_tls" in fields:
            clean["verify_tls"] = _boolean(fields["verify_tls"], "verify_tls")
        if "url" in fields:
            clean["url"] = await self.check_address(fields["url"])
        try:
            created, record = await asyncio.to_thread(repository.save_target, target_id, clean)
        except CapReached:
            raise TargetError(
                "too_many_targets", f"at most {limits.MAX_TARGETS} targets are possible", status=409
            ) from None
        await self._changed()
        return created, self._manage_view(record)

    async def delete(self, target_id: str) -> None:
        check_id(target_id)
        if not await asyncio.to_thread(repository.delete_target, target_id):
            raise TargetError("not_found", "no such target", status=404)
        await self._changed()

    async def test(self, body: Any) -> dict[str, Any]:
        """Probe an address once and answer coarsely. Stores nothing."""
        fields = _only(body, _TEST_FIELDS)
        url = await self.check_address(fields.get("url"))
        verify = _boolean(fields["verify_tls"], "verify_tls") if "verify_tls" in fields else False
        return result_view(await probe(url, verify, resolver=self.resolver))

    @staticmethod
    def _manage_view(record: TargetRecord) -> dict[str, Any]:
        return {
            "id": record.id,
            "name": record.name,
            "group": record.group,
            "url": record.url,
            "verify_tls": record.verify_tls,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }


def result_view(result: ProbeResult) -> dict[str, Any]:
    view: dict[str, Any] = {"reachable": result.ok}
    if result.ok and result.ms is not None:
        view["response_ms"] = result.ms
    if not result.ok and result.detail:
        view["detail"] = result.detail
    return view
