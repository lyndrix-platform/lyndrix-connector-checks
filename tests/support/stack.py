"""One simulated core instance: context, target service, connector, host simulator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.logic.checker import Tuning
from app.logic.connector import ChecksConnector
from app.logic.service import ConnectorService
from tests.support.ctx import Cluster, FakeCtx
from tests.support.host_sim import HostSim
from tests.support.resolver import FakeResolver

FAST = Tuning(
    interval=0.15, max_parallel=10, probe_timeout=1.0, linger=0.3, batch_interval=0.02, query_budget=3.0, jitter=0.0
)


@dataclass
class Stack:
    ctx: FakeCtx
    service: ConnectorService
    connector: ChecksConnector
    host: HostSim
    resolver: FakeResolver

    async def add_target(self, target_id: str, url: str, **fields: Any) -> dict[str, Any]:
        _created, view = await self.service.targets.put(target_id, {"name": target_id.title(), "url": url, **fields})
        return view

    async def stop(self) -> None:
        await self.connector.stop()


async def make_stack(
    *,
    tuning: Tuning = FAST,
    ctx: FakeCtx | None = None,
    cluster: Cluster | None = None,
    name: str = "a",
    start: bool = True,
    resolver: FakeResolver | None = None,
    prober: Any = None,
) -> Stack:
    resolver = resolver or FakeResolver()
    ctx = ctx or FakeCtx(name=name, cluster=cluster)
    service = ConnectorService(ctx, tuning, resolver=resolver, prober=prober)
    stack = Stack(ctx, service, service.connector, HostSim(ctx), resolver)
    if start:
        service.db_ready = True
        service.connector.start()
        await stack.host.until(lambda: ctx.bus.topics("dash:accounts"))
        if service.connector._ready is not None:
            await service.connector._ready
    return stack
