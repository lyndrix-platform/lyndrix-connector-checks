"""Two core instances in one process: two connectors, two buses, one database."""

import asyncio

import httpx
import pytest

from app.api.router import PERM_MANAGE
from tests.conftest import identity
from tests.support.api_app import build_app
from tests.support.ctx import Cluster
from tests.support.resolver import FakeResolver
from tests.support.stack import make_stack

LATE = "binary_sensor.late"


@pytest.fixture()
async def pair(db, server):
    cluster = Cluster()
    resolver = FakeResolver({"target.example": ["127.0.0.1"]})
    a = await make_stack(cluster=cluster, name="a", resolver=resolver)
    b = await make_stack(cluster=cluster, name="b", resolver=resolver)
    yield a, b
    await a.stop()
    await b.stop()


def client(stack):
    app = build_app(stack.service.targets, identity(PERM_MANAGE, username="admin"))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def url(server, path="/late"):
    return f"http://target.example:{server.port}{path}"


async def test_a_target_created_on_a_is_offered_by_b(pair, server):
    a, b = pair
    b.host.want([LATE])
    await asyncio.sleep(0.1)
    assert b.host.full_states()[0]["changes"] == {}, "B does not know the target yet"
    async with client(a) as api:
        assert (
            await api.put("/targets/late", json={"name": "Late", "url": url(server), "group": "g"})
        ).status_code == 201
    await b.host.until(lambda: b.host.latest(LATE) and b.host.latest(LATE)["s"] == "on")
    assert b.host.latest(LATE)["a"]["friendly_name"] == "Late" and b.host.latest(LATE)["a"]["group"] == "g"
    changed = b.ctx.bus.topics("checks:targets_changed")
    assert len(changed) == 1 and changed[0] == {"connector": "checks", "_origin": "a"}
    assert [t for t, _p in a.ctx.cluster_emits] == ["checks:targets_changed"]
    assert a.ctx.bus.topics("dash:state") == [], "A has no demand: it probed nothing and sent nothing"
    assert a.connector.checker.targets.keys() == {"late"}


async def test_each_instance_probes_only_what_its_own_host_wants(pair, server):
    a, b = pair
    await a.add_target("late", url(server))
    await b.host.until(lambda: "late" in b.connector.checker.targets)
    assert server.requests == []
    b.host.want([LATE])
    await b.host.until(lambda: b.host.latest(LATE) and b.host.latest(LATE)["s"] == "on")
    assert not a.connector.checker.probing and a.host.phases() == []
    assert (await a.host.states([LATE]))["result"]["states"][LATE]["s"] == "on", "a query is answered on any instance"


async def test_a_deletion_on_a_withdraws_the_entity_on_b(pair, server):
    a, b = pair
    await a.add_target("late", url(server))
    await b.host.until(lambda: "late" in b.connector.checker.targets)
    b.host.want([LATE])
    await b.host.until(lambda: b.host.latest(LATE) and b.host.latest(LATE)["s"] == "on")
    async with client(a) as api:
        assert (await api.delete("/targets/late")).status_code == 200
    await b.host.until(lambda: any(batch["changes"].get(LATE, 1) is None for batch in b.host.batches()))
    assert b.connector.checker.targets == {}


async def test_a_new_address_on_a_resets_b(pair, server):
    a, b = pair
    await a.add_target("late", url(server))
    await b.host.until(lambda: "late" in b.connector.checker.targets)
    b.host.want([LATE])
    await b.host.until(lambda: b.host.latest(LATE) and b.host.latest(LATE)["s"] == "on")
    server.routes["/other"] = (503, {}, "")
    async with client(a) as api:
        await api.put("/targets/late", json={"url": url(server, "/other")})
    await b.host.until(lambda: b.host.latest(LATE)["s"] == "off")


async def test_a_peer_event_for_another_connector_or_without_origin_is_ignored(pair, server):
    a, b = pair
    await a.add_target("late", url(server))
    await b.host.until(lambda: "late" in b.connector.checker.targets)
    reads = []
    from app.logic import repository

    real = repository.list_targets
    repository.list_targets = lambda: reads.append(1) or real()
    try:
        b.ctx.bus.emit("checks:targets_changed", {"connector": "other", "_origin": "x"})
        b.ctx.bus.emit("checks:targets_changed", {"connector": "checks"})  # our own announcement: no _origin
        b.ctx.bus.emit("checks:targets_changed", None)
        await asyncio.sleep(0.1)
    finally:
        repository.list_targets = real
    assert reads == []


async def test_a_database_hiccup_keeps_the_known_targets(pair, server, monkeypatch):
    a, b = pair
    await a.add_target("late", url(server))
    await b.host.until(lambda: "late" in b.connector.checker.targets)
    from app.logic import repository

    def broken():
        raise RuntimeError("database gone")

    monkeypatch.setattr(repository, "list_targets", broken)
    await b.connector.reload()
    assert "late" in b.connector.checker.targets, "a failed read must not withdraw every entity"
