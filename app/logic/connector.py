"""The bus side: the ``dash:*`` contract of Extended Dashboards, spoken for the online check.

* ``hello`` on start and on every ``dash:discover`` (always the same content: a different ``hello`` without a
  ``bye`` in between would lock the name), then ``accounts``; ``bye`` on stop.
* There is no ``account_schema``: the connector needs no credentials and has exactly the shared account
  ``default``. The ``accounts`` message (only ``default``) is optional for such a connector; it is sent anyway,
  like the host's demo connector does.
* The ``Checker`` (``checker.py``) decides what is probed. A ``dash:want`` with entities and a ``states`` query are
  demand. Calls are refused: this connector declares no actions.
* ``dash:state`` batches go out at most every ``batch_interval`` seconds, only for wanted entities, and never while
  the want is empty.

Targets live in the shared database; a change is announced to the other instances (``checks:targets_changed``
with ``cluster=True``), which re-read.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import Any

from core.api import get_logger

from ..model import limits
from ..version import VERSION
from .checker import Checker, Tuning
from .netguard import Resolver, system_resolver
from .targets import TargetService

log = get_logger("Plugin:ConnectorChecks")

DISCOVER = "dash:discover"
WANT = "dash:want"
CALL = "dash:call"
QUERY = "dash:query"
HELLO = "dash:hello"
ACCOUNTS = "dash:accounts"
BYE = "dash:bye"
STATUS = "dash:status"
STATE = "dash:state"
CALL_RESULT = "dash:call_result"
QUERY_RESULT = "dash:query_result"
TARGETS_CHANGED = "checks:targets_changed"

SUBSCRIBES = (DISCOVER, WANT, CALL, QUERY, TARGETS_CHANGED)
EMITS = (HELLO, ACCOUNTS, BYE, STATUS, STATE, CALL_RESULT, QUERY_RESULT, TARGETS_CHANGED)

CAPABILITIES = ["state"]
DOMAINS = [limits.ENTITY_DOMAIN]
I18N_NAMESPACE = "connector_checks"


def hello_payload() -> dict[str, Any]:
    return {
        "connector": limits.CONNECTOR_NAME,
        "name": "Online checks",
        "version": VERSION,
        "i18n_namespace": I18N_NAMESPACE,
        "domains": list(DOMAINS),
        "capabilities": list(CAPABILITIES),
        "actions": {},
    }


def accounts_payload() -> dict[str, Any]:
    return {
        "connector": limits.CONNECTOR_NAME,
        "accounts": [
            {"id": limits.ACCOUNT_ID, "label": "Online checks", "scope": "shared", "groups": [], "default": True}
        ],
    }


class ChecksConnector:
    def __init__(
        self,
        ctx: Any,
        targets: TargetService,
        tuning: Tuning | None = None,
        *,
        resolver: Resolver = system_resolver,
        prober: Any = None,
    ) -> None:
        self._ctx = ctx
        self._targets = targets
        extra = {} if prober is None else {"prober": prober}
        self.checker = Checker(self, tuning, resolver=resolver, **extra)
        self._subscribed = False
        self._running = False
        self._ready: asyncio.Task[None] | None = None
        self._reload_lock = asyncio.Lock()
        self._pending: dict[str, dict[str, Any] | None] = {}
        self._pending_full = False
        self._flush_handle: asyncio.TimerHandle | None = None
        targets.on_change(self._on_local_change)

    # ── Lifecycle ────────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._running

    @property
    def tuning(self) -> Tuning:
        return self.checker.tuning

    def start(self) -> None:
        if not self._subscribed:
            for topic, handler in (
                (DISCOVER, self._on_discover),
                (WANT, self._on_want),
                (CALL, self._on_call),
                (QUERY, self._on_query),
                (TARGETS_CHANGED, self._on_targets_changed),
            ):
                self._ctx.subscribe(topic)(handler)
            self._subscribed = True
        self._running = True
        self._ctx.emit(HELLO, hello_payload())
        self._ctx.emit(ACCOUNTS, accounts_payload())
        self._ready = asyncio.get_running_loop().create_task(self.reload(first=True), name="checks-load-targets")

    async def stop(self) -> None:
        """Say goodbye, stop every probe."""
        self._running = False
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self._ctx.emit(BYE, {"connector": limits.CONNECTOR_NAME})
        ready, self._ready = self._ready, None
        if ready is not None and not ready.done():
            ready.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await ready
        await self.checker.close()
        self._pending.clear()

    async def _on_discover(self, _payload: Any = None) -> None:
        if not self._running:
            return
        self._ctx.emit(HELLO, hello_payload())
        self._ctx.emit(ACCOUNTS, accounts_payload())

    # ── Targets ──────────────────────────────────────────────────────────────

    async def reload(self, *, first: bool = False) -> None:
        """Read the targets from the shared database. A failed read keeps the known list (a hiccup must not
        withdraw every entity)."""
        async with self._reload_lock:
            try:
                records = await self._targets.records()
            except Exception as exc:
                if first:
                    # Expected on the very first start: the table is created on db:connected, a moment later.
                    log.info(f"targets not readable yet ({type(exc).__name__})")
                else:
                    log.warning(f"reading the targets failed ({type(exc).__name__})")
                return
            if self._running:
                self.checker.set_targets({record.id: record for record in records})

    async def _on_local_change(self) -> None:
        """An administrator changed a target here: re-read, tell the other instances."""
        if self._running:
            await self.reload()
        self._ctx.emit(TARGETS_CHANGED, {"connector": limits.CONNECTOR_NAME}, cluster=True)

    async def _on_targets_changed(self, payload: Any) -> None:
        # Without _origin it is our own announcement - already applied.
        if not self._running or not isinstance(payload, dict) or not payload.get("_origin"):
            return
        if payload.get("connector") != limits.CONNECTOR_NAME:
            return
        await self.reload()

    # CheckerHost ------------------------------------------------------------

    def status(self, phase: str) -> None:
        self._ctx.emit(STATUS, {"connector": limits.CONNECTOR_NAME, "account": limits.ACCOUNT_ID, "phase": phase})

    def queue_state(self, changes: Mapping[str, dict[str, Any] | None], *, full: bool) -> None:
        if not self._running:
            return
        if full:
            self._pending = {}
            self._pending_full = True
        self._pending.update(changes)
        if self._flush_handle is None:
            self._flush_handle = asyncio.get_running_loop().call_later(self.tuning.batch_interval, self.flush)

    def flush(self) -> None:
        """Send what is pending as one ``dash:state``. Only wanted entities, never while the want is empty."""
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        pending, self._pending = self._pending, {}
        full, self._pending_full = self._pending_full, False
        wanted = self.checker.wanted
        if not wanted:
            return
        changes = {e: s for e, s in pending.items() if e in wanted and not (full and s is None)}
        if changes or full:
            self._ctx.emit(
                STATE,
                {"connector": limits.CONNECTOR_NAME, "account": limits.ACCOUNT_ID, "full": full, "changes": changes},
            )

    # ── Want ─────────────────────────────────────────────────────────────────

    async def _on_want(self, payload: Any) -> None:
        if not self._running or not isinstance(payload, dict) or payload.get("connector") != limits.CONNECTOR_NAME:
            return
        entities = payload.get("entities")
        if payload.get("account") != limits.ACCOUNT_ID or not isinstance(entities, list):
            return
        wanted = frozenset(e for e in entities if limits.valid_entity_id(e))
        if len(wanted) > limits.MAX_ENTITIES_PER_ACCOUNT:
            return
        await self._until_loaded()
        if self._running:
            self.checker.set_wanted(wanted)

    async def _until_loaded(self) -> None:
        ready = self._ready
        if ready is not None and not ready.done():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(ready)

    # ── Requests ─────────────────────────────────────────────────────────────

    def _reply(self, topic: str, request_id: str, result: Any = None, error: tuple[str, str] | None = None) -> None:
        if error is None:
            self._ctx.emit(topic, {"request_id": request_id, "ok": True, "result": result})
        else:
            code, message = error
            self._ctx.emit(
                topic,
                {
                    "request_id": request_id,
                    "ok": False,
                    "error": {"code": code, "message": message[: limits.MAX_ERROR_TEXT]},
                },
            )

    def _request_id(self, payload: Any) -> str | None:
        if not self._running or not isinstance(payload, dict) or payload.get("connector") != limits.CONNECTOR_NAME:
            return None
        request_id = payload.get("request_id")
        return request_id if isinstance(request_id, str) and 0 < len(request_id) <= 64 else None

    async def _on_call(self, payload: Any) -> None:
        """This connector declares no actions: every call is refused, nothing is probed or connected."""
        request_id = self._request_id(payload)
        if request_id is None:
            return
        if payload.get("account") != limits.ACCOUNT_ID:
            return self._reply(CALL_RESULT, request_id, error=("unknown_account", "no such account"))
        self._reply(CALL_RESULT, request_id, error=("action_not_declared", "this connector has no actions"))

    async def _on_query(self, payload: Any) -> None:
        request_id = self._request_id(payload)
        if request_id is None:
            return
        try:
            await self._query(request_id, payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a request must always be answered
            log.error(f"a query failed unexpectedly ({type(exc).__name__})", exc_info=True)
            self._reply(QUERY_RESULT, request_id, error=("internal_error", "the query failed"))

    async def _query(self, request_id: str, payload: dict[str, Any]) -> None:
        # Every check first - nothing is probed for a request that is refused.
        if payload.get("account") != limits.ACCOUNT_ID:
            return self._reply(QUERY_RESULT, request_id, error=("unknown_account", "no such account"))
        if payload.get("kind") != "states":
            return self._reply(QUERY_RESULT, request_id, error=("unsupported_query", "only states is available"))
        params = payload.get("params")
        ids = params.get("entity_ids") if isinstance(params, dict) and set(params) == {"entity_ids"} else None
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= limits.MAX_STATES_PER_QUERY
            or len(set(map(str, ids))) != len(ids)
            or not all(limits.valid_entity_id(i) for i in ids)
        ):
            return self._reply(QUERY_RESULT, request_id, error=("bad_parameter", "entity_ids: 1-50 distinct valid ids"))
        await self._until_loaded()
        targets = [t for t in (limits.target_of(i) for i in ids) if t is not None]
        self.checker.acquire()
        try:
            states = await self.checker.states_for(targets)
        finally:
            self.checker.release()
        self._reply(QUERY_RESULT, request_id, {"states": states})

    # ── Health ───────────────────────────────────────────────────────────────

    def health_details(self) -> dict[str, Any]:
        """Cheap, no I/O: what this instance holds right now."""
        return {
            "targets": len(self.checker.targets),
            "wanted": len(self.checker.wanted_targets()),
            "probing": self.checker.probing,
        }
