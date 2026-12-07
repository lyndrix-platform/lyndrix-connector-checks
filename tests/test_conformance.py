"""The host's conformance suite, run against this connector with local servers behind it.

Needs a checkout of the host plugin: ``EDASH_HOST_PATH=/path/to/lyndrix-plugin-extended-dashboards``.
"""

import pytest

from app.model import limits
from tests.support import host_suite
from tests.support.ctx import FakeCtx
from tests.support.resolver import FakeResolver
from tests.support.stack import FAST, make_stack

pytestmark = pytest.mark.skipif(host_suite.host_path() is None, reason=host_suite.skip_reason())

ENTITIES = ["binary_sensor.alpha_test", "binary_sensor.beta_test"]


async def test_conformance_suite_passes(db, server):
    conformance_mod, bus_mod, _protocol = host_suite.load()
    bus = bus_mod.MemoryBus()
    ctx = FakeCtx(name="connector", bus=bus.context("connector"))
    # the connector talks through the host's MemoryBus context; settings come from the stand-in
    ctx.subscribe, ctx.emit = bus.context("connector").subscribe, bus.context("connector").emit
    stack = await make_stack(ctx=ctx, start=False, resolver=FakeResolver({"target.example": ["127.0.0.1"]}))
    stack.service.db_ready = True
    for entity in ENTITIES:
        await stack.add_target(limits.target_of(entity), f"http://target.example:{server.port}/")
    stack.connector.start()
    report = await conformance_mod.ConnectorConformance(
        bus,
        limits.CONNECTOR_NAME,
        entities=ENTITIES,
        stop=stack.connector.stop,
        remove_entity=lambda _account, entity: stack.service.targets.delete(limits.target_of(entity)),
        linger=FAST.linger,
    ).run()
    report.assert_ok()
    assert not bus.errors, bus.errors
    skipped = {c.name for c in report.checks if c.passed is None}
    # No actions, no history/registries, no personal accounts, no connection limit: exactly these are skipped.
    assert skipped == {
        "call without want connects on demand",
        "query without want succeeds",
        "call: bad parameters refused",
        "call: foreign personal account refused",
        "query: foreign personal account refused",
        "states: foreign personal account refused",
        "call at the connection cap answers not_connected",
    }, skipped
    assert len(report.checks) >= 20
    print(f"conformance: {sum(c.passed is True for c in report.checks)} passed, {len(skipped)} skipped")
