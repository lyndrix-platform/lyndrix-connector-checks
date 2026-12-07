"""Probing on demand: which targets are looked at, when, and what the result is.

Nothing is probed without demand. Demand is a non-empty ``dash:want`` (the entities a host shows right now) or a
running ``states`` query. While a want is non-empty, each wanted target is probed every ``interval`` seconds (with
jitter, at most ``max_parallel`` at once); when the want turns empty, probing stops at once and the account reports
``idle`` after the linger (the contract's 60 s).

The account ``default`` has no remote login, so its phases are about demand only: ``connected`` while someone needs
it (or lingers), ``idle`` otherwise. ``connecting`` is never reported (there is nothing to connect to),
``auth_failed`` and ``error`` never occur.

Results are cached. A cached result older than ``STALE_AFTER_INTERVALS`` intervals is shown as ``unknown`` (nothing
refreshed it while nobody looked). ``lc`` moves only when ``s`` does.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.api import get_logger

from ..model import limits, states
from .netguard import Resolver, system_resolver
from .probe import ProbeResult, probe
from .repository import TargetRecord

log = get_logger("Plugin:ConnectorChecks:Checker")

Prober = Callable[[str, bool, Resolver, float], Awaitable[ProbeResult]]


async def default_prober(url: str, verify_tls: bool, resolver: Resolver, timeout: float) -> ProbeResult:
    return await probe(url, verify_tls, resolver=resolver, timeout=timeout)


@dataclass(frozen=True)
class Tuning:
    """Timings and caps. Tests shorten them."""

    interval: float = float(limits.DEFAULT_INTERVAL_SECONDS)
    max_parallel: int = limits.DEFAULT_MAX_PARALLEL
    probe_timeout: float = limits.PROBE_TIMEOUT_SECONDS
    linger: float = limits.LINGER_SECONDS
    batch_interval: float = limits.BATCH_INTERVAL_SECONDS
    query_budget: float = limits.QUERY_BUDGET_SECONDS
    jitter: float = limits.JITTER


class CheckerHost(Protocol):
    def status(self, phase: str) -> None: ...

    def queue_state(self, changes: Mapping[str, dict[str, Any] | None], *, full: bool) -> None: ...


@dataclass
class _Entry:
    """What is known about one target."""

    ok: bool | None = None
    ms: int | None = None
    detail: str | None = None
    checked: float = 0.0  # monotonic time of the last result
    s: str = states.UNKNOWN
    lc: int = 0
    sent: dict[str, Any] | None = None  # the last state queued for the host


class Checker:
    def __init__(
        self,
        host: CheckerHost,
        tuning: Tuning | None = None,
        *,
        resolver: Resolver = system_resolver,
        prober: Prober = default_prober,
    ) -> None:
        self._host = host
        self.tuning = tuning or Tuning()
        self._resolver = resolver
        self._prober = prober
        self.targets: dict[str, TargetRecord] = {}
        self.wanted: frozenset[str] = frozenset()
        self.phase = "idle"
        self._entries: dict[str, _Entry] = {}
        self._next: dict[str, float] = {}
        self._inflight: dict[str, asyncio.Task[ProbeResult]] = {}
        self._busy = 0
        self._loop_task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._idle: asyncio.TimerHandle | None = None
        self._semaphore = asyncio.Semaphore(self.tuning.max_parallel)
        self._closed = False

    # ── Read side ────────────────────────────────────────────────────────────

    @property
    def probing(self) -> bool:
        return self._loop_task is not None and not self._loop_task.done()

    @property
    def demanded(self) -> bool:
        return bool(self.wanted) or self._busy > 0

    def wanted_targets(self) -> list[str]:
        """The wanted entities that are targets, sorted."""
        found = (limits.target_of(entity) for entity in self.wanted)
        return sorted(t for t in found if t is not None and t in self.targets)

    def _entry(self, target_id: str) -> _Entry:
        entry = self._entries.get(target_id)
        if entry is None:
            entry = self._entries[target_id] = _Entry(lc=int(time.time()))
        return entry

    def entity(self, target_id: str) -> dict[str, Any]:
        """The target's state now (``{s, a, lc}``), with staleness applied and ``lc`` kept in step with ``s``."""
        record, entry = self.targets[target_id], self._entry(target_id)
        age = time.monotonic() - entry.checked
        fresh = entry.ok is not None and age <= limits.STALE_AFTER_INTERVALS * self.tuning.interval
        state = states.UNKNOWN if not fresh else (states.ON if entry.ok else states.OFF)
        if state != entry.s:
            entry.s, entry.lc = state, int(time.time())
        attrs = states.attributes(record.name, record.group, state, entry.ms, entry.detail)
        return states.wire(state, attrs, entry.lc)

    def fresh_for_query(self, target_id: str) -> bool:
        entry = self._entries.get(target_id)
        return entry is not None and entry.ok is not None and time.monotonic() - entry.checked <= self.tuning.interval

    # ── Tuning ───────────────────────────────────────────────────────────────

    def set_tuning(self, tuning: Tuning) -> None:
        if tuning.max_parallel != self.tuning.max_parallel:
            self._semaphore = asyncio.Semaphore(tuning.max_parallel)  # running probes finish on the old one
        self.tuning = tuning
        self._wake.set()

    # ── Targets ──────────────────────────────────────────────────────────────

    def set_targets(self, records: dict[str, TargetRecord]) -> None:
        """Bring the known targets in line with the stored ones. A deleted target is withdrawn (``null``) from a
        host that wants it; a changed address starts over (``unknown`` until probed again)."""
        previous, self.targets = self.targets, records
        changes: dict[str, dict[str, Any] | None] = {}
        for target_id in previous.keys() - records.keys():
            self._forget(target_id)
            if limits.entity_id(target_id) in self.wanted:
                changes[limits.entity_id(target_id)] = None
        for target_id, record in records.items():
            old = previous.get(target_id)
            if old is not None and (old.url, old.verify_tls) != (record.url, record.verify_tls):
                self._forget_result(target_id)
            if old != record and limits.entity_id(target_id) in self.wanted:
                changes[limits.entity_id(target_id)] = self._publish_value(target_id)
        if changes:
            self._host.queue_state(changes, full=False)
        self._wake.set()
        if self.wanted and not self.probing:
            self._ensure_loop()

    def _forget_result(self, target_id: str) -> None:
        self._entries.pop(target_id, None)
        self._next.pop(target_id, None)
        task = self._inflight.pop(target_id, None)
        if task is not None:
            task.cancel()

    def _forget(self, target_id: str) -> None:
        self._forget_result(target_id)

    def _publish_value(self, target_id: str) -> dict[str, Any]:
        value = self.entity(target_id)
        self._entry(target_id).sent = value
        return value

    # ── Demand ───────────────────────────────────────────────────────────────

    def set_wanted(self, entities: frozenset[str]) -> None:
        """The complete set the host needs (empty = no demand from the stream)."""
        if self._closed:
            return
        previous, self.wanted = self.wanted, entities
        for gone in previous - entities:
            target = limits.target_of(gone)
            entry = self._entries.get(target) if target else None
            if entry is not None:
                entry.sent = None  # shown from scratch if it is wanted again
        if not entities:
            for entry in self._entries.values():
                entry.sent = None
            self._stop_loop()
            self._evaluate_demand()
            return
        self._enter_demand()
        if not previous:
            full = {limits.entity_id(t): self._publish_value(t) for t in self.wanted_targets()}
            self._host.queue_state(full, full=True)
        else:
            added = {
                limits.entity_id(t): self._publish_value(t)
                for t in self.wanted_targets()
                if limits.entity_id(t) in entities - previous
            }
            if added:
                self._host.queue_state(added, full=False)
        self._ensure_loop()
        self._wake.set()

    def acquire(self) -> None:
        """A ``states`` query begins: demand of its own."""
        self._busy += 1
        self._enter_demand()

    def release(self) -> None:
        self._busy = max(0, self._busy - 1)
        self._evaluate_demand()

    def _enter_demand(self) -> None:
        self._cancel_idle()
        self._set_phase("connected")

    def _evaluate_demand(self) -> None:
        """The linger counts from the later of "want empty" and "last query done"."""
        self._cancel_idle()
        if self.demanded or self._closed or self.phase == "idle":
            return
        self._idle = asyncio.get_running_loop().call_later(self.tuning.linger, self._go_idle)

    def _go_idle(self) -> None:
        self._idle = None
        if not self.demanded:
            self._set_phase("idle")

    def _cancel_idle(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None

    def _set_phase(self, phase: str) -> None:
        if phase != self.phase:
            self.phase = phase
            self._host.status(phase)

    # ── Probing ──────────────────────────────────────────────────────────────

    def _ensure_loop(self) -> None:
        if self._closed or self.probing or not self.wanted_targets():
            return
        self._loop_task = asyncio.get_running_loop().create_task(self._run(), name="checks-probe-loop")

    def _stop_loop(self) -> None:
        task, self._loop_task = self._loop_task, None
        if task is not None and not task.done():
            task.cancel()

    def _due_in(self, target_id: str, now: float) -> float:
        return self._next.get(target_id, 0.0) - now

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while not self._closed:
            wanted = self.wanted_targets()
            if not wanted:
                return
            now = loop.time()
            for target_id in wanted:
                if self._due_in(target_id, now) <= 0:
                    spread = self.tuning.interval * random.uniform(1 - self.tuning.jitter, 1 + self.tuning.jitter)
                    self._next[target_id] = now + spread
                    if target_id not in self._inflight:
                        self.start_probe(target_id)
            delay = min(max(0.01, min(self._due_in(t, now) for t in wanted)), 1.0)
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), delay)

    def start_probe(self, target_id: str) -> asyncio.Task[ProbeResult]:
        """The probe of a target — the one already running if there is one."""
        task = self._inflight.get(target_id)
        if task is None or task.done():
            task = asyncio.get_running_loop().create_task(self._probe(target_id), name="checks-probe")
            self._inflight[target_id] = task
        return task

    async def _probe(self, target_id: str) -> ProbeResult:
        record = self.targets[target_id]
        key = (record.url, record.verify_tls)
        try:
            async with self._semaphore:
                result = await self._prober(record.url, record.verify_tls, self._resolver, self.tuning.probe_timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a probe must always end in a result
            log.warning(f"a probe failed unexpectedly ({type(exc).__name__})")
            result = ProbeResult(False, detail="error")
        finally:
            if self._inflight.get(target_id) is asyncio.current_task():
                self._inflight.pop(target_id, None)
        current = self.targets.get(target_id)
        if current is None or (current.url, current.verify_tls) != key:
            return result  # the target was deleted or re-addressed meanwhile: this answer is about something else
        entry = self._entry(target_id)
        entry.ok, entry.ms, entry.detail, entry.checked = result.ok, result.ms, result.detail, time.monotonic()
        entity = limits.entity_id(target_id)
        if entity in self.wanted:
            value = self.entity(target_id)
            if states.differs(entry.sent, value):
                entry.sent = value
                self._host.queue_state({entity: value}, full=False)
        return result

    async def states_for(self, target_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The state of the named targets now: a fresh result as it is, otherwise one probe (within the budget;
        a target that did not answer in time is ``unknown``). Unknown targets are left out."""
        wanted = [t for t in target_ids if t in self.targets]
        pending = [self.start_probe(t) for t in wanted if not self.fresh_for_query(t)]
        if pending:
            await asyncio.wait(pending, timeout=self.tuning.query_budget)
        reply: dict[str, dict[str, Any]] = {}
        for target_id in wanted:
            if target_id not in self.targets:
                continue
            value = self.entity(target_id) if self.fresh_for_query(target_id) else None
            reply[limits.entity_id(target_id)] = (
                {"s": value["s"], "lc": value["lc"]} if value is not None else {"s": states.UNKNOWN}
            )
        return reply

    # ── Close ────────────────────────────────────────────────────────────────

    async def close(self) -> None:
        self._closed = True
        self._cancel_idle()
        self._stop_loop()
        tasks = list(self._inflight.values())
        self._inflight.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
