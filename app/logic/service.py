"""Wiring of one connector instance: targets, bus side, settings, database readiness.

Not a module-level singleton: ``entrypoint.py`` creates one per plugin load, and the tests create two to simulate
two core instances.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from core.api import get_logger

from ..model import database, limits
from .checker import Tuning
from .connector import ChecksConnector
from .netguard import Resolver, system_resolver
from .targets import TargetService

log = get_logger("Plugin:ConnectorChecks:Service")


def _int_setting(raw: Any, default: int, bounds: tuple[int, int]) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return min(max(value, bounds[0]), bounds[1])


def tuning_from_settings(settings: dict[str, Any], base: Tuning | None = None) -> Tuning:
    return replace(
        base or Tuning(),
        interval=float(
            _int_setting(settings.get("interval_seconds"), limits.DEFAULT_INTERVAL_SECONDS, limits.INTERVAL_RANGE)
        ),
        max_parallel=_int_setting(settings.get("max_parallel"), limits.DEFAULT_MAX_PARALLEL, limits.MAX_PARALLEL_RANGE),
    )


class ConnectorService:
    def __init__(
        self, ctx: Any, tuning: Tuning | None = None, *, resolver: Resolver = system_resolver, prober: Any = None
    ) -> None:
        self.ctx = ctx
        self.targets = TargetService(resolver)
        self.connector = ChecksConnector(ctx, self.targets, tuning, resolver=resolver, prober=prober)
        self.db_ready = False

    async def init_db(self, reason: str) -> None:
        """Create the table once the database is there (also on every reconnect), then read the targets."""
        try:
            await asyncio.to_thread(database.ensure_tables)
        except Exception as exc:
            log.error(f"creating the table failed ({type(exc).__name__}): {exc}")
            return
        self.db_ready = True
        log.info(f"table ready ({reason})")
        if self.connector.running:
            await self.connector.reload()

    async def apply_settings(self) -> None:
        try:
            settings = await self.ctx.aget_all_settings()
        except Exception as exc:
            log.warning(f"reading the settings failed ({type(exc).__name__})")
            return
        self.connector.checker.set_tuning(
            tuning_from_settings(settings if isinstance(settings, dict) else {}, self.connector.tuning)
        )
