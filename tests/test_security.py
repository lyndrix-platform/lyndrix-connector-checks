"""What leaves the connector: nothing of an answer, an address or a URL — on the bus, in a reply or in a log line."""

import json
import logging

import httpx
import pytest

from app.api.router import PERM_MANAGE
from tests.conftest import identity
from tests.support.api_app import build_app
from tests.support.resolver import FakeResolver
from tests.support.servers import (
    BODY_MARKER,
    HEADER_MARKER,
    LocalServer,
    free_port,
    have_openssl,
    self_signed_server_context,
)
from tests.support.stack import make_stack

PATH_MARKER = "path-marker-0003"
QUERY_MARKER = "query-marker-0004"
ALLOWED_DETAILS = {"timeout", "refused", "dns", "tls", "http_5xx", "blocked", "protocol", "error"}


@pytest.fixture()
async def world(db, caplog):
    caplog.set_level(logging.DEBUG)
    ok = await LocalServer().start()
    silent = await LocalServer().start()
    silent.silent = True
    elsewhere = await LocalServer().start()
    secure = await LocalServer(tls=self_signed_server_context()).start() if have_openssl() else None
    ok.routes[f"/{PATH_MARKER}"] = (200, {"X-Marker": HEADER_MARKER, "Set-Cookie": "s=1"}, BODY_MARKER)
    ok.routes["/err"] = (503, {"X-Marker": HEADER_MARKER}, BODY_MARKER)
    ok.routes["/go"] = (301, {"Location": f"http://127.0.0.1:{elsewhere.port}/{HEADER_MARKER}"}, BODY_MARKER)
    resolver = FakeResolver(
        {"secret-host.example": ["127.0.0.1"], "rebind.example": ["127.0.0.1"], "secure.example": ["127.0.0.1"]}
    )
    stack = await make_stack(resolver=resolver)
    base = f"http://secret-host.example:{ok.port}"
    targets = {
        "up": f"{base}/{PATH_MARKER}?q={QUERY_MARKER}",
        "err": f"{base}/err",
        "redirect": f"{base}/go",
        "refused": f"http://secret-host.example:{free_port()}/{PATH_MARKER}",
        "slow": f"http://secret-host.example:{silent.port}/{PATH_MARKER}",
        "nodns": f"http://nothing-{PATH_MARKER}.example/",
        "rebind": f"http://rebind.example:{ok.port}/{PATH_MARKER}",
    }
    if secure is not None:
        targets["tls"] = f"https://secure.example:{secure.port}/{PATH_MARKER}"
    for target_id, url in targets.items():
        await stack.add_target(target_id, url, verify_tls=True, name=target_id.title())
    resolver.mapping["rebind.example"] = ["169.254.169.254"]  # changes after the save check: DNS rebinding
    yield stack, targets, (ok, silent, elsewhere, secure)
    await stack.stop()
    for server in (ok, silent, elsewhere, secure):
        if server is not None:
            await server.stop()


def everything_sent(stack):
    return json.dumps(stack.ctx.bus.history, default=str)


async def test_nothing_of_the_answer_the_address_or_the_url_reaches_the_bus_or_the_log(world, caplog):
    stack, targets, (_ok, _silent, elsewhere, _secure) = world
    entities = [f"binary_sensor.{t}" for t in targets]
    stack.host.want(entities)
    await stack.host.until(
        lambda: all(stack.host.latest(e) and stack.host.latest(e)["s"] != "unknown" for e in entities), timeout=6
    )
    reply = await stack.host.states(entities, timeout=12)
    stack.host.want([])
    sent = everything_sent(stack) + json.dumps(reply) + caplog.text
    for secret in (
        BODY_MARKER,
        HEADER_MARKER,
        PATH_MARKER,
        QUERY_MARKER,
        "secret-host",
        "rebind.example",
        "secure.example",
        "127.0.0.1",
        "169.254",
    ):
        assert secret not in sent, secret
    assert elsewhere.requests == [], "the redirect was not followed"
    for target in targets:
        state = stack.host.latest(f"binary_sensor.{target}")
        assert set(state["a"]) <= {"friendly_name", "device_class", "group", "response_ms", "detail"}
        assert state["a"].get("detail", "timeout") in ALLOWED_DETAILS


async def test_each_outcome_has_its_coarse_reason(world):
    stack, targets, _servers = world
    entities = [f"binary_sensor.{t}" for t in targets]
    stack.host.want(entities)
    await stack.host.until(
        lambda: all(stack.host.latest(e) and stack.host.latest(e)["s"] != "unknown" for e in entities), timeout=6
    )
    seen = {t: stack.host.latest(f"binary_sensor.{t}") for t in targets}
    assert seen["up"]["s"] == "on" and seen["redirect"]["s"] == "on"
    expected = {"err": "http_5xx", "refused": "refused", "slow": "timeout", "nodns": "dns", "rebind": "blocked"}
    if "tls" in targets:
        expected["tls"] = "tls"
    for target, detail in expected.items():
        assert (seen[target]["s"], seen[target]["a"]["detail"]) == ("off", detail), target


async def test_only_the_admin_route_ever_shows_an_address(world):
    stack, targets, _servers = world
    app = build_app(stack.service.targets, identity(username="reader"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        text = (await api.get("/targets")).text
    assert "secret-host" not in text and PATH_MARKER not in text and "url" not in text
    app.state.identity = identity(PERM_MANAGE)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        assert "secret-host" in (await api.get("/targets")).text
        # a failed probe through the test route is just as coarse
        denied = (await api.post("/targets/test", json={"url": targets["err"]})).text
    assert BODY_MARKER not in denied and HEADER_MARKER not in denied
