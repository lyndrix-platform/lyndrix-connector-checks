"""What this connector sends, read by the host's own parsers (from the checkout ``EDASH_HOST_PATH`` points at)."""

import json

import pytest

from app.logic.connector import hello_payload
from tests.support import host_suite
from tests.support.resolver import FakeResolver
from tests.support.stack import make_stack

pytestmark = pytest.mark.skipif(host_suite.host_path() is None, reason=host_suite.skip_reason())


@pytest.fixture()
def host():
    _conformance, _bus, protocol = host_suite.load()
    return protocol


def test_the_hello_is_valid_for_the_host(host):
    hello = host.parse_hello(json.loads(json.dumps(hello_payload())))
    assert hello.connector == "checks" and hello.account_schema is None, "no credentials: exactly one account, default"
    assert hello.ignored_capabilities == () and hello.capabilities == {"state"}
    assert hello.domains == {"binary_sensor"} and hello.actions == {}


async def test_states_and_replies_are_valid_for_the_host(db, server, host):
    stack = await make_stack(resolver=FakeResolver({"target.example": ["127.0.0.1"]}))
    await stack.add_target("web", f"http://target.example:{server.port}/")
    server.routes["/down"] = (503, {}, "")
    await stack.add_target("down", f"http://target.example:{server.port}/down")
    stack.host.want(["binary_sensor.web", "binary_sensor.down"])
    await stack.host.until(lambda: (stack.host.latest("binary_sensor.down") or {}).get("s") == "off")
    for batch in stack.host.batches():
        parsed = host.parse_state_batch(json.loads(json.dumps(batch)))
        assert parsed.connector == "checks" and parsed.account == "default"
    reply = await stack.host.states(["binary_sensor.web", "binary_sensor.down", "binary_sensor.gone"])
    parsed_reply = host.parse_reply(reply)
    assert parsed_reply.ok is True
    wanted = frozenset({"binary_sensor.web", "binary_sensor.down", "binary_sensor.gone"})
    assert set(host.parse_states_result(parsed_reply.result, wanted)) == {"binary_sensor.web", "binary_sensor.down"}
    refused = host.parse_reply(await stack.host.call("binary_sensor.web", "turn_on"))
    assert refused.ok is False and refused.error_code == "action_not_declared"
    await stack.stop()
