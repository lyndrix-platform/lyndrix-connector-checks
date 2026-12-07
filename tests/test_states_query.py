"""The ``states`` query: the state now, without a want; one probe on demand when the cache has nothing fresh."""

import asyncio
from dataclasses import replace

import pytest

from tests.support.resolver import FakeResolver
from tests.support.stack import FAST, make_stack

WEB = "binary_sensor.web"
DB = "binary_sensor.db"


@pytest.fixture()
async def stack(db, server):
    stack = await make_stack(resolver=FakeResolver({"target.example": ["127.0.0.1"]}))
    base = f"http://target.example:{server.port}"
    await stack.add_target("web", f"{base}/web")
    await stack.add_target("db", f"{base}/db")
    await stack.host.until(lambda: len(stack.connector.checker.targets) == 2)
    yield stack
    await stack.stop()


async def test_a_states_query_probes_once_per_target_and_names_only_what_was_asked(stack, server):
    reply = await stack.host.states([WEB, DB, "binary_sensor.nothing", "sensor.web"])
    assert reply["ok"] is True
    states = reply["result"]["states"]
    assert set(states) == {WEB, DB}, "unknown ids are left out: the host reads that as unknown"
    for entry in states.values():
        assert set(entry) == {"s", "lc"} and entry["s"] == "on" and isinstance(entry["lc"], int)
    assert sorted(server.request_paths) == ["/db", "/web"]


async def test_a_fresh_result_is_answered_from_the_cache(stack, server):
    await stack.host.states([WEB])
    await stack.host.states([WEB])
    assert server.request_paths == ["/web"]
    await asyncio.sleep(FAST.interval + 0.05)
    await stack.host.states([WEB])
    assert server.request_paths == ["/web", "/web"], "older than one interval: probed again"


async def test_a_not_reachable_target_is_off(stack, server):
    server.default_status = 503
    reply = await stack.host.states([WEB])
    assert reply["result"]["states"][WEB]["s"] == "off"


async def test_a_states_query_is_demand_but_sends_no_state(stack, server):
    await stack.host.states([WEB])
    assert stack.host.phases() == ["connected"]
    await asyncio.sleep(FAST.linger + 0.2)
    assert stack.host.phases() == ["connected", "idle"]
    assert stack.host.batches() == []
    count = len(server.requests)
    await asyncio.sleep(FAST.interval * 3)
    assert len(server.requests) == count, "one probe, no schedule"


async def test_a_target_that_does_not_answer_in_the_budget_is_unknown(db, server):
    stack = await make_stack(
        tuning=replace(FAST, query_budget=0.2, probe_timeout=2.0),
        resolver=FakeResolver({"target.example": ["127.0.0.1"]}),
    )
    await stack.add_target("slow", f"http://target.example:{server.port}/slow")
    server.silent = True
    reply = await stack.host.states(["binary_sensor.slow"])
    assert reply["ok"] and reply["result"]["states"] == {"binary_sensor.slow": {"s": "unknown"}}
    await stack.stop()


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"account": "haus", "kind": "states", "params": {"entity_ids": [WEB]}}, "unknown_account"),
        (
            {"account": "default", "kind": "history", "params": {"entity_id": WEB, "from": 0, "to": 1}},
            "unsupported_query",
        ),
        ({"account": "default", "kind": "states", "params": {"entity_ids": [WEB], "x": 1}}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": {}}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": None}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": {"entity_ids": []}}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": {"entity_ids": WEB}}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": {"entity_ids": [WEB, WEB]}}, "bad_parameter"),
        ({"account": "default", "kind": "states", "params": {"entity_ids": ["Not An Entity"]}}, "bad_parameter"),
        (
            {
                "account": "default",
                "kind": "states",
                "params": {"entity_ids": [f"binary_sensor.t{i}" for i in range(51)]},
            },
            "bad_parameter",
        ),
        ({"account": "default", "kind": "states", "params": {"entity_ids": [7]}}, "bad_parameter"),
    ],
)
async def test_a_refused_query_probes_and_connects_nothing(stack, server, kwargs, code):
    reply = await stack.host.query(**kwargs)
    assert reply["ok"] is False and reply["error"]["code"] == code and "request_id" in reply
    assert server.requests == [] and stack.host.phases() == []


async def test_fifty_ids_are_the_limit_and_it_is_accepted(stack, server):
    reply = await stack.host.states([f"binary_sensor.t{i}" for i in range(50)])
    assert reply["ok"] and reply["result"] == {"states": {}}


async def test_calls_are_refused_because_there_are_no_actions(stack, server):
    reply = await stack.host.call(WEB, "turn_on")
    assert reply["ok"] is False and reply["error"]["code"] == "action_not_declared" and "request_id" in reply
    reply = await stack.host.call(WEB, "turn_on", account="haus")
    assert reply["error"]["code"] == "unknown_account"
    assert server.requests == [] and stack.host.phases() == []


async def test_hello_and_accounts(stack):
    hello = stack.ctx.bus.topics("dash:hello")[-1]
    assert hello == {
        "connector": "checks",
        "name": "Online checks",
        "version": "0.1.0",
        "i18n_namespace": "connector_checks",
        "domains": ["binary_sensor"],
        "capabilities": ["state"],
        "actions": {},
    }
    assert "account_schema" not in hello
    assert stack.ctx.bus.topics("dash:accounts")[-1] == {
        "connector": "checks",
        "accounts": [{"id": "default", "label": "Online checks", "scope": "shared", "groups": [], "default": True}],
    }
    stack.host.discover()
    await stack.host.until(lambda: len(stack.ctx.bus.topics("dash:hello")) == 2)
    assert stack.ctx.bus.topics("dash:hello")[0] == stack.ctx.bus.topics("dash:hello")[1], "always the same content"
