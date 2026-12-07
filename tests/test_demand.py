"""Probing only on demand: no want, no request. A want probes on a schedule; a dropped want stops it."""

import asyncio
import itertools
import time
from dataclasses import replace

import pytest

from app.logic.probe import ProbeResult
from tests.support.resolver import FakeResolver
from tests.support.stack import FAST, make_stack

WEB = "binary_sensor.web"
DB = "binary_sensor.db"


@pytest.fixture()
async def stack(db, server):
    stack = await make_stack(resolver=FakeResolver({"target.example": ["127.0.0.1"]}))
    base = f"http://target.example:{server.port}"
    await stack.add_target("web", f"{base}/web", name="Web", group="apps")
    await stack.add_target("db", f"{base}/db", name="Database", group="nodes")
    await stack.host.until(lambda: len(stack.connector.checker.targets) == 2)
    yield stack
    await stack.stop()


async def test_without_a_want_nothing_is_requested_and_nothing_is_sent(stack, server):
    await asyncio.sleep(FAST.interval * 4)
    assert server.requests == []
    assert stack.host.batches() == [] and stack.host.phases() == []
    assert not stack.connector.checker.probing


async def test_a_want_probes_every_interval_and_reports_the_result(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    first = stack.host.full_states()[0]
    assert first["connector"] == "checks" and first["account"] == "default" and first["full"] is True
    assert set(first["changes"]) == {WEB}, "only what was wanted"
    assert first["changes"][WEB]["s"] in ("unknown", "on"), "the first result may already be in the same batch"
    await stack.host.until(lambda: server.request_paths.count("/web") >= 4, timeout=3)
    assert "/db" not in server.request_paths, "only wanted targets are probed"
    state = stack.host.latest(WEB)
    assert state["a"]["friendly_name"] == "Web" and state["a"]["device_class"] == "connectivity"
    assert state["a"]["group"] == "apps" and isinstance(state["a"]["response_ms"], int)
    assert set(state["a"]) == {"friendly_name", "device_class", "group", "response_ms"}
    assert stack.host.phases() == ["connected"]


async def test_the_interval_is_kept(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: len(server.requests) >= 1)
    started = time.monotonic()
    await asyncio.sleep(FAST.interval * 6.5)
    probes = len(server.requests) - 1
    assert 5 <= probes <= 7, f"about one probe per {FAST.interval}s, got {probes} in {time.monotonic() - started:.2f}s"


async def test_a_dropped_want_stops_probing_and_the_account_goes_idle_after_the_linger(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: len(server.requests) >= 2)
    stack.host.want([])
    await asyncio.sleep(0.05)  # an answer that was on its way may still arrive
    count = len(server.requests)
    assert stack.host.phases() == ["connected"], "lingers first"
    await asyncio.sleep(FAST.linger + FAST.interval * 3)
    assert len(server.requests) == count, "no request after the want was dropped"
    assert stack.host.phases() == ["connected", "idle"]
    assert not stack.connector.checker.probing


async def test_wanting_again_during_the_linger_keeps_the_phase_and_sends_a_full_state(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    stack.host.want([])
    await asyncio.sleep(0.1)
    stack.host.want([WEB])
    await stack.host.until(lambda: len(stack.host.full_states()) == 2)
    await asyncio.sleep(FAST.linger + 0.2)
    assert stack.host.phases() == ["connected"], "no idle: demand came back within the linger"


async def test_lc_moves_only_when_s_changes(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    on_lc = stack.host.latest(WEB)["lc"]
    await stack.host.until(lambda: server.request_paths.count("/web") >= 5)
    assert stack.host.latest(WEB)["lc"] == on_lc
    assert {s["lc"] for b in stack.host.batches() for e, s in b["changes"].items() if e == WEB and s["s"] == "on"} == {
        on_lc
    }
    await asyncio.sleep(1.1)  # lc has second resolution: make a change visible
    server.routes["/web"] = (503, {}, "")
    await stack.host.until(lambda: stack.host.latest(WEB)["s"] == "off")
    off = stack.host.latest(WEB)
    assert off["lc"] > on_lc
    assert off["a"]["detail"] == "http_5xx" and "response_ms" not in off["a"]
    off_lc = off["lc"]
    await stack.host.until(lambda: server.request_paths.count("/web") >= 9)
    assert stack.host.latest(WEB)["lc"] == off_lc


async def test_a_stale_result_is_unknown_when_looked_at_again(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    stack.host.want([])
    await asyncio.sleep(FAST.interval * 2 + 0.2)
    count = len(server.requests)
    server.silent = True  # the next probe will hang: the full state must not claim "on"
    stack.host.want([WEB])
    await stack.host.until(lambda: len(stack.host.full_states()) == 2)
    assert stack.host.full_states()[1]["changes"][WEB]["s"] == "unknown"
    await stack.host.until(lambda: len(server.requests) > count)


async def test_entities_that_are_not_targets_are_ignored(stack, server):
    stack.host.want(["binary_sensor.nothing", "sensor.web", "light.web", "binary_sensor.Web", "web"])
    await asyncio.sleep(FAST.interval * 3)
    assert server.requests == []
    assert stack.host.full_states()[0]["changes"] == {}, "a full state with nothing in it: everything is 'removed'"


async def test_a_want_for_another_account_or_connector_is_ignored(stack, server):
    stack.host.bus.emit("dash:want", {"connector": "checks", "account": "other", "entities": [WEB]})
    stack.host.bus.emit("dash:want", {"connector": "ha", "account": "default", "entities": [WEB]})
    stack.host.bus.emit("dash:want", {"connector": "checks", "account": "default", "entities": "binary_sensor.web"})
    stack.host.bus.emit("dash:want", None)
    await asyncio.sleep(FAST.interval * 3)
    assert server.requests == [] and stack.host.phases() == []


async def test_a_second_entity_added_to_the_want_gets_a_state_of_its_own(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    stack.host.want([WEB, DB])
    await stack.host.until(lambda: stack.host.latest(DB) and stack.host.latest(DB)["s"] == "on")
    assert len(stack.host.full_states()) == 1, "only the first want from an empty set is full"
    stack.host.want([DB])
    await asyncio.sleep(0.05)
    count_web = server.request_paths.count("/web")
    await asyncio.sleep(FAST.interval * 3)
    assert server.request_paths.count("/web") == count_web, "the dropped entity is no longer probed"


# ── Targets that come and go while wanted ────────────────────────────────────


async def test_a_deleted_target_is_withdrawn_with_null(stack, server):
    stack.host.want([WEB, DB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(DB))
    await stack.service.targets.delete("web")
    await stack.host.until(lambda: any(b["changes"].get(WEB, 1) is None for b in stack.host.batches()))
    withdrawn = next(b for b in stack.host.batches() if b["changes"].get(WEB, 1) is None)
    assert withdrawn["full"] is False
    count = server.request_paths.count("/web")
    await asyncio.sleep(FAST.interval * 3)
    assert server.request_paths.count("/web") == count, "a deleted target is not probed any more"
    assert stack.host.latest(DB)["s"] == "on"


async def test_a_target_created_later_appears_for_a_host_that_already_wants_it(stack, server):
    stack.host.want(["binary_sensor.late"])
    await asyncio.sleep(0.1)
    assert stack.host.full_states()[0]["changes"] == {}
    await stack.add_target("late", f"http://target.example:{server.port}/late")
    await stack.host.until(
        lambda: stack.host.latest("binary_sensor.late") and stack.host.latest("binary_sensor.late")["s"] == "on"
    )


async def test_a_changed_address_starts_over(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    server.routes["/moved"] = (503, {}, "")
    await stack.service.targets.put("web", {"url": f"http://target.example:{server.port}/moved"})
    assert stack.connector.checker.entity("web")["s"] == "unknown", "the old answer is not kept for a new address"
    await stack.host.until(lambda: stack.host.latest(WEB)["s"] == "off")


async def test_a_rename_reaches_a_wanting_host(stack, server):
    stack.host.want([WEB])
    await stack.host.until(lambda: stack.host.latest(WEB) and stack.host.latest(WEB)["s"] == "on")
    await stack.service.targets.put("web", {"name": "Shop", "group": "shops"})
    await stack.host.until(lambda: stack.host.latest(WEB)["a"]["friendly_name"] == "Shop")
    assert stack.host.latest(WEB)["a"]["group"] == "shops" and stack.host.latest(WEB)["s"] == "on"


# ── Scheduling ───────────────────────────────────────────────────────────────


async def test_at_most_max_parallel_probes_run_at_once(db):
    running, peak = 0, 0

    async def prober(_url, _verify, _resolver, _timeout):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.05)
        running -= 1
        return ProbeResult(True, ms=1)

    stack = await make_stack(
        tuning=replace(FAST, max_parallel=2), prober=prober, resolver=FakeResolver({"x.example": ["127.0.0.1"]})
    )
    for index in range(8):
        await stack.add_target(f"t{index}", "http://x.example/")
    stack.host.want([f"binary_sensor.t{index}" for index in range(8)])
    await stack.host.until(
        lambda: all(
            stack.host.latest(f"binary_sensor.t{i}") and stack.host.latest(f"binary_sensor.t{i}")["s"] == "on"
            for i in range(8)
        )
    )
    assert peak == 2
    await stack.stop()


async def test_state_batches_are_at_most_every_100_ms_and_bundle_changes(db):

    async def prober(_url, _verify, _resolver, _timeout):
        up = int(time.monotonic() / 0.03) % 2 == 0  # flips every 30 ms for every target
        return ProbeResult(up, ms=1, detail=None if up else "refused")

    tuning = replace(FAST, interval=0.01, batch_interval=0.1)
    stack = await make_stack(tuning=tuning, prober=prober, resolver=FakeResolver({"x.example": ["127.0.0.1"]}))
    for index in range(4):
        await stack.add_target(f"t{index}", "http://x.example/")
    stamps: list[float] = []
    stack.ctx.bus.subscribers.setdefault("dash:state", []).append(lambda _p: stamps.append(time.monotonic()))
    stack.host.want([f"binary_sensor.t{index}" for index in range(4)])
    await asyncio.sleep(0.7)
    stack.host.want([])
    assert len(stamps) >= 3
    assert all(b - a >= 0.09 for a, b in itertools.pairwise(stamps)), "a batch every 100 ms at most"
    assert max(len(b["changes"]) for b in stack.host.batches()) >= 2, "several changes share a message"
    await stack.stop()


async def test_the_interval_is_jittered(db, monkeypatch):
    import app.logic.checker as checker_module

    asked: list[tuple[float, float]] = []
    real = checker_module.random.uniform
    monkeypatch.setattr(checker_module.random, "uniform", lambda a, b: asked.append((a, b)) or real(a, b))

    async def prober(*_args):
        return ProbeResult(True, ms=1)

    stack = await make_stack(
        tuning=replace(FAST, jitter=0.1), prober=prober, resolver=FakeResolver({"x.example": ["127.0.0.1"]})
    )
    await stack.add_target("t", "http://x.example/")
    stack.host.want(["binary_sensor.t"])
    await stack.host.until(lambda: asked)
    assert asked[0] == pytest.approx((0.9, 1.1))
    await stack.stop()


async def test_a_prober_that_raises_ends_in_an_error_result_not_a_dead_loop(db):
    calls = 0

    async def prober(*_args):
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    stack = await make_stack(prober=prober, resolver=FakeResolver({"x.example": ["127.0.0.1"]}))
    await stack.add_target("t", "http://x.example/")
    stack.host.want(["binary_sensor.t"])
    await stack.host.until(lambda: calls >= 3)
    assert stack.host.latest("binary_sensor.t")["a"]["detail"] == "error"
    await stack.stop()


async def test_stopping_cancels_running_probes_and_says_bye(db, server):
    stack = await make_stack(resolver=FakeResolver({"target.example": ["127.0.0.1"]}))
    server.silent = True
    await stack.add_target("t", f"http://target.example:{server.port}/")
    stack.host.want(["binary_sensor.t"])
    await stack.host.until(lambda: server.requests)
    await stack.stop()
    assert stack.ctx.bus.topics("dash:bye") == [{"connector": "checks"}]
    assert not stack.connector.checker.probing and not stack.connector.checker._inflight
    await asyncio.sleep(0.05)
    stack.host.want(["binary_sensor.t"])
    await asyncio.sleep(0.1)
    assert len(server.requests) == 1, "a stopped connector probes nothing"
