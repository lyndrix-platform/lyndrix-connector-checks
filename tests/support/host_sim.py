"""The host's side of the conversation, for tests that do not use the conformance suite."""

from __future__ import annotations

import asyncio
from typing import Any

from tests.support.ctx import FakeCtx

ACCOUNT = "default"


class HostSim:
    """Plays the Extended Dashboards host on one instance's bus."""

    def __init__(self, ctx: FakeCtx) -> None:
        self.ctx = ctx
        self.bus = ctx.bus

    def discover(self) -> None:
        self.bus.emit("dash:discover", {})

    def want(self, entities: list[str], account: str = ACCOUNT) -> None:
        self.bus.emit("dash:want", {"connector": "checks", "account": account, "entities": list(entities)})

    async def call(self, entity_id: str, action: str, data: Any = None, account: str = ACCOUNT) -> dict[str, Any]:
        payload = {
            "connector": "checks",
            "account": account,
            "entity_id": entity_id,
            "action": action,
            "data": data or {},
            "user": "tester",
        }
        reply = await self.ctx.request("dash:call", payload, reply_topic="dash:call_result", timeout=5.0)
        assert reply is not None, "no reply to dash:call"
        return reply

    async def query(
        self, kind: str, params: dict[str, Any], account: str = ACCOUNT, timeout: float = 12.0
    ) -> dict[str, Any]:
        payload = {"connector": "checks", "account": account, "kind": kind, "params": params, "user": "tester"}
        reply = await self.ctx.request("dash:query", payload, reply_topic="dash:query_result", timeout=timeout)
        assert reply is not None, "no reply to dash:query"
        return reply

    async def states(self, entity_ids: list[str], **kwargs: Any) -> dict[str, Any]:
        return await self.query("states", {"entity_ids": entity_ids}, **kwargs)

    async def until(self, predicate: Any, timeout: float = 3.0) -> Any:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            value = predicate()
            if value:
                return value
            if loop.time() > deadline:
                raise AssertionError("condition not reached in time")
            await asyncio.sleep(0.01)

    def batches(self) -> list[dict[str, Any]]:
        return self.bus.topics("dash:state")

    def full_states(self) -> list[dict[str, Any]]:
        return [p for p in self.batches() if p["full"]]

    def latest(self, entity: str) -> dict[str, Any] | None:
        """The last state sent for ``entity`` (``None`` when it was withdrawn or never sent)."""
        found: dict[str, Any] | None = None
        for batch in self.batches():
            if entity in batch["changes"]:
                found = batch["changes"][entity]
        return found

    def phases(self) -> list[str]:
        return self.bus.phases(ACCOUNT)
