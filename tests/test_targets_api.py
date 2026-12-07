"""The /targets routes: rights, validation, limits, error format, cluster event."""

import json

import httpx
import pytest

from app.api.router import PERM_MANAGE
from app.logic import repository
from app.model import limits
from tests.conftest import identity
from tests.support.api_app import build_app
from tests.support.resolver import FakeResolver
from tests.support.servers import BODY_MARKER
from tests.support.stack import make_stack


@pytest.fixture()
async def stack(db):
    resolver = FakeResolver({"target.example": ["127.0.0.1"], "meta.example": ["169.254.169.254"]})
    stack = await make_stack(resolver=resolver)
    yield stack
    await stack.stop()


def client(stack, who=None):
    app = build_app(stack.service.targets, who)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def admin():
    return identity(PERM_MANAGE, username="admin")


def reader():
    return identity(username="reader")


def assert_error(response, status, code, field=None):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code and isinstance(error["message"], str) and error["message"]
    assert error.get("field") == field
    assert set(response.json()) == {"error"} and set(error) <= {"code", "message", "field"}


# ── Rights ───────────────────────────────────────────────────────────────────


async def test_a_signed_out_caller_gets_401(stack):
    async with client(stack) as api:
        assert (await api.get("/targets")).status_code == 401
        assert (await api.put("/targets/web", json={"name": "W", "url": "http://target.example/"})).status_code == 401


async def test_writing_needs_exactly_targets_manage(stack):
    others = [
        reader(),
        identity(f"plugin:{limits.PLUGIN_ID}:api:write", "api:write", "plugin:lyndrix.connector.ha:targets.manage"),
        identity(f"plugin:{limits.PLUGIN_ID}:accounts.manage"),
    ]
    for who in others:
        async with client(stack, who) as api:
            for response in (
                await api.put("/targets/web", json={"name": "W", "url": "http://target.example/"}),
                await api.delete("/targets/web"),
                await api.post("/targets/test", json={"url": "http://target.example/"}),
            ):
                assert_error(response, 403, "forbidden")
    assert await stack.service.targets.records() == [], "nothing was stored"
    assert stack.ctx.cluster_emits == []


async def test_a_reader_sees_id_name_and_group_but_never_an_address(stack):
    async with client(stack, admin()) as api:
        await api.put("/targets/web", json={"name": "Web", "url": "http://target.example/x", "group": "apps"})
    async with client(stack, reader()) as api:
        listed = (await api.get("/targets")).json()
    assert listed == {"targets": [{"id": "web", "name": "Web", "group": "apps"}]}
    assert "target.example" not in json.dumps(listed)
    async with client(stack, admin()) as api:
        full = (await api.get("/targets")).json()["targets"][0]
    assert full["url"] == "http://target.example/x" and full["verify_tls"] is False
    assert set(full) == {"id", "name", "group", "url", "verify_tls", "created_at", "updated_at"}


# ── Create, change, delete ───────────────────────────────────────────────────


async def test_create_change_delete(stack):
    async with client(stack, admin()) as api:
        created = await api.put("/targets/web", json={"name": "Web", "url": "http://target.example/"})
        assert created.status_code == 201
        body = created.json()
        assert (
            body["id"] == "web" and body["group"] == "" and body["verify_tls"] is False
        ), "verification is off by default"
        changed = await api.put("/targets/web", json={"group": "apps", "verify_tls": True})
        assert changed.status_code == 200
        assert (
            changed.json()["name"] == "Web" and changed.json()["url"] == "http://target.example/"
        ), "left out = unchanged"
        assert changed.json()["group"] == "apps" and changed.json()["verify_tls"] is True
        assert changed.json()["created_at"] == body["created_at"]
        assert (await api.delete("/targets/web")).json() == {"deleted": "web"}
        assert_error(await api.delete("/targets/web"), 404, "not_found")
        assert (await api.get("/targets")).json() == {"targets": []}


async def test_every_change_is_announced_to_the_other_instances(stack):
    async with client(stack, admin()) as api:
        await api.put("/targets/web", json={"name": "Web", "url": "http://target.example/"})
        await api.put("/targets/web", json={"name": "Shop"})
        await api.delete("/targets/web")
        await api.put("/targets/BAD", json={"name": "x", "url": "http://target.example/"})  # refused: no event
        await api.delete("/targets/web")  # 404: no event
        await api.post("/targets/test", json={"url": "http://target.example:1/"})  # stores nothing: no event
    assert stack.ctx.cluster_emits == [("checks:targets_changed", {"connector": "checks"})] * 3


@pytest.mark.parametrize("target_id", ["Web", "1web", "_web", "we-b", "we b", "w" * 49, "ü", "web.x", "WEB"])
async def test_a_bad_id_is_refused(stack, target_id):
    async with client(stack, admin()) as api:
        response = await api.put(f"/targets/{target_id}", json={"name": "x", "url": "http://target.example/"})
        assert_error(response, 422, "invalid_id", "id")
        assert_error(await api.delete(f"/targets/{target_id}"), 422, "invalid_id", "id")


async def test_the_longest_id_is_fine(stack):
    async with client(stack, admin()) as api:
        assert (
            await api.put(f"/targets/a{'b' * 47}", json={"name": "x", "url": "http://target.example/"})
        ).status_code == 201


@pytest.mark.parametrize(
    ("body", "code", "field"),
    [
        ({"url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": "x"}, "invalid_field", "url"),
        ({"name": "", "url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": "   ", "url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": "x" * 81, "url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": "a\nb", "url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": 5, "url": "http://target.example/"}, "invalid_field", "name"),
        ({"name": "x", "url": "http://target.example/", "group": "g" * 41}, "invalid_field", "group"),
        ({"name": "x", "url": "http://target.example/", "group": ["a"]}, "invalid_field", "group"),
        ({"name": "x", "url": "http://target.example/", "verify_tls": "yes"}, "invalid_field", "verify_tls"),
        ({"name": "x", "url": "http://target.example/", "extra": 1}, "invalid_field", "extra"),
        ({"name": "x", "url": "ftp://target.example/"}, "invalid_url", "url"),
        ({"name": "x", "url": "http://u:p@target.example/"}, "invalid_url", "url"),
        ({"name": "x", "url": "http://target.example/#f"}, "invalid_url", "url"),
        ({"name": "x", "url": "http://target.example/" + "a" * 500}, "invalid_url", "url"),
        ({"name": "x", "url": None}, "invalid_url", "url"),
        ({"name": "x", "url": "http://169.254.169.254/latest"}, "address_refused", "url"),
        ({"name": "x", "url": "http://[fe80::1]/"}, "address_refused", "url"),
        ({"name": "x", "url": "http://0.0.0.0:80/"}, "address_refused", "url"),
        ({"name": "x", "url": "http://meta.example/"}, "address_refused", "url"),
        (["name"], "invalid_body", None),
        ("text", "invalid_body", None),
        (None, "invalid_body", None),
    ],
)
async def test_validation(stack, body, code, field):
    async with client(stack, admin()) as api:
        assert_error(await api.put("/targets/web", json=body), 422, code, field)
        assert (await api.get("/targets")).json() == {"targets": []}


async def test_a_name_that_does_not_resolve_yet_is_accepted(stack):
    async with client(stack, admin()) as api:
        assert (
            await api.put("/targets/new", json={"name": "New", "url": "http://not-yet.example/"})
        ).status_code == 201


async def test_private_and_loopback_addresses_are_accepted(stack):
    async with client(stack, admin()) as api:
        for index, url in enumerate(
            ["http://10.0.0.5/", "http://127.0.0.1:8080/", "http://[::1]:8080/", "http://192.168.1.2/"]
        ):
            assert (await api.put(f"/targets/t{index}", json={"name": "n", "url": url})).status_code == 201


async def test_a_change_to_a_forbidden_address_is_refused_and_keeps_the_old_one(stack):
    async with client(stack, admin()) as api:
        await api.put("/targets/web", json={"name": "Web", "url": "http://target.example/"})
        assert_error(await api.put("/targets/web", json={"url": "http://meta.example/"}), 422, "address_refused", "url")
        assert (await api.get("/targets")).json()["targets"][0]["url"] == "http://target.example/"


@pytest.mark.parametrize("raw", [b"{", b"nope", b"\xff\xfe"])
async def test_a_body_that_is_not_json(stack, raw):
    async with client(stack, admin()) as api:
        response = await api.put("/targets/web", content=raw, headers={"content-type": "application/json"})
        assert_error(response, 400, "invalid_json")


async def test_a_large_body_is_refused_before_it_is_read_whole(stack):
    async with client(stack, admin()) as api:
        big = json.dumps({"name": "x", "url": "http://target.example/", "group": "g" * (limits.MAX_BODY_BYTES + 1)})
        assert_error(
            await api.put("/targets/web", content=big, headers={"content-type": "application/json"}),
            413,
            "body_too_large",
        )

        async def chunks():  # no Content-Length: the cap must hold for a stream as well
            for _ in range(limits.MAX_BODY_BYTES // 1024 + 2):
                yield b" " * 1024

        assert_error(await api.put("/targets/web", content=chunks()), 413, "body_too_large")


async def test_at_most_200_targets(stack):
    from app.model.database import get_session
    from app.model.models import TargetRow

    with get_session() as session:
        session.add_all(
            TargetRow(id=f"t{i}", name="n", url="http://target.example/") for i in range(limits.MAX_TARGETS)
        )
        session.commit()
    async with client(stack, admin()) as api:
        assert_error(
            await api.put("/targets/one_more", json={"name": "n", "url": "http://target.example/"}),
            409,
            "too_many_targets",
        )
        assert (
            await api.put("/targets/t5", json={"name": "renamed"})
        ).status_code == 200, "changing one at the cap is fine"
        assert (await api.delete("/targets/t5")).status_code == 200
        assert (
            await api.put("/targets/one_more", json={"name": "n", "url": "http://target.example/"})
        ).status_code == 201
    assert len(repository.list_targets()) == limits.MAX_TARGETS


# ── Test route ───────────────────────────────────────────────────────────────


async def test_the_test_route_answers_coarsely_and_stores_nothing(stack, server):
    server.routes["/up"] = (200, {}, BODY_MARKER)
    server.routes["/down"] = (503, {}, BODY_MARKER)
    stack.resolver.mapping["target.example"] = ["127.0.0.1"]
    base = f"http://target.example:{server.port}"
    async with client(stack, admin()) as api:
        up = (await api.post("/targets/test", json={"url": f"{base}/up"})).json()
        assert (
            up["reachable"] is True and isinstance(up["response_ms"], int) and set(up) == {"reachable", "response_ms"}
        )
        down = (await api.post("/targets/test", json={"url": f"{base}/down"})).json()
        assert down == {"reachable": False, "detail": "http_5xx"}
        nope = (await api.post("/targets/test", json={"url": "http://not-yet.example/"})).json()
        assert nope == {"reachable": False, "detail": "dns"}
        assert_error(
            await api.post("/targets/test", json={"url": "http://meta.example/"}), 422, "address_refused", "url"
        )
        assert_error(await api.post("/targets/test", json={}), 422, "invalid_url", "url")
        assert_error(
            await api.post("/targets/test", json={"url": f"{base}/up", "name": "x"}), 422, "invalid_field", "name"
        )
        assert (await api.get("/targets")).json() == {"targets": []}
    assert BODY_MARKER not in json.dumps([up, down, nope])
