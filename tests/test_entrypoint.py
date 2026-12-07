"""entrypoint.py: manifest (read the way the installer reads it), declared topics, setup wiring, health, locales."""

import ast
import importlib
import importlib.util
import json
import logging
import re
import sys
import types

import pytest

from app.logic.connector import EMITS, SUBSCRIBES, hello_payload
from app.version import VERSION
from tests.conftest import HAVE_CORE, REPO_ROOT
from tests.core_stub import FakeIdentity  # noqa: F401  (keeps the stub import explicit)

_PKG = "_connector_checks_under_test"


def _get(obj, key):
    return obj[key] if isinstance(obj, dict) else getattr(obj, key)


def _declared(manifest, kind):
    return _get(manifest.permissions, kind)


class SetupCtx:
    """Enough of ``ModuleContext`` for ``setup()``; enforces the manifest's subscribe/emit declarations."""

    def __init__(self, manifest):
        self.manifest = manifest
        self.handlers = {}
        self.routers = []
        self.tasks = []
        self.log = logging.getLogger("test.connector_checks.setup")
        self.events = []
        self.secrets = {}

    def subscribe(self, topic):
        assert topic in _declared(self.manifest, "subscribe"), f"undeclared subscribe: {topic}"

        def decorator(fn):
            self.handlers[topic] = fn
            return fn

        return decorator

    def emit(self, topic, payload=None, *, cluster=False):
        assert topic in _declared(self.manifest, "emit"), f"undeclared emit: {topic}"
        self.events.append((topic, payload, cluster))

    def register_routes(self, router, public=False):
        self.routers.append((router, public))

    def create_task(self, coro, *, name=None):
        self.tasks.append((name, coro))

    async def aget_all_settings(self):
        return {"interval_seconds": "45", "max_parallel": "3"}

    async def aget_secret(self, key):
        return self.secrets.get(key)

    async def aset_secret(self, key, value):
        self.secrets[key] = value
        return True


@pytest.fixture()
def entrypoint(db, monkeypatch):
    """``entrypoint.py`` imported the way the core does - as a member of a package, so its relative imports resolve -
    sharing the test's ``app``."""
    if f"{_PKG}.entrypoint" not in sys.modules:
        for name in ("app.api.router", "app.logic.service", "app.logic.connector"):
            importlib.import_module(name)
        package = types.ModuleType(_PKG)
        package.__path__ = [str(REPO_ROOT)]
        sys.modules[_PKG] = package
        for name in list(sys.modules):
            if name == "app" or name.startswith("app."):
                sys.modules[f"{_PKG}.{name}"] = sys.modules[name]
        spec = importlib.util.spec_from_file_location(f"{_PKG}.entrypoint", REPO_ROOT / "entrypoint.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    module = sys.modules[f"{_PKG}.entrypoint"]
    monkeypatch.setattr(module, "_service", None)
    monkeypatch.setattr(module, "db_instance", db)  # the entrypoint imports it from core.api
    return module


def _manifest_call():
    tree = ast.parse((REPO_ROOT / "entrypoint.py").read_text(encoding="utf-8"))
    return next(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and node.targets[0].id == "manifest"  # type: ignore[attr-defined]
    )


def test_id_and_version_are_string_literals_the_installer_can_read():
    call = _manifest_call()
    literals = {kw.arg: kw.value.value for kw in call.keywords if isinstance(kw.value, ast.Constant)}
    assert literals["id"] == "lyndrix.connector.checks"
    assert literals["version"] == "0.1.0" == VERSION
    assert literals["type"] == "PLUGIN" and literals["kind"] == "connector"
    assert literals["min_core_version"] == "1.13.0"
    assert literals["placement"] == "any" and literals["auto_enable_on_install"] is False
    assert literals["repo_url"] == "https://github.com/lyndrix-platform/lyndrix-connector-checks"


def test_manifest(entrypoint):
    manifest = entrypoint.manifest
    assert _get(manifest, "tags") == ["monitoring", "dashboard"]
    assert [(_get(d, "id"), _get(d, "version_constraint")) for d in _get(manifest, "dependencies")] == [
        ("lyndrix.plugin.extended_dashboards", ">=0.1.0")
    ]
    assert [_get(p, "id") for p in _get(manifest, "custom_permissions")] == ["targets.manage"]
    assert _get(manifest, "i18n_namespace") == hello_payload()["i18n_namespace"]
    assert not getattr(manifest, "account_schema", None), "no account schema: exactly one account, default"
    roles = _get(manifest, "roles")
    assert [_get(r, "permissions") for r in roles] == [["plugin:lyndrix.connector.checks:targets.manage"]]


def test_every_topic_is_declared(entrypoint):
    manifest = entrypoint.manifest
    subscribe, emit = set(_declared(manifest, "subscribe")), set(_declared(manifest, "emit"))
    assert {"dash:discover", "dash:want", "dash:call", "dash:query", "checks:targets_changed"} <= subscribe
    assert {
        "dash:hello",
        "dash:accounts",
        "dash:bye",
        "dash:status",
        "dash:state",
        "dash:call_result",
        "dash:query_result",
        "checks:targets_changed",
    } <= emit
    assert set(SUBSCRIBES) <= subscribe and set(EMITS) <= emit
    assert {"db:connected", "plugin:settings_changed"} <= subscribe


def test_the_connector_only_uses_declared_topics_at_runtime():
    """Every ``dash:*`` / ``checks:*`` string literal in the code is in the manifest's lists."""
    used = set()
    for path in (REPO_ROOT / "app").rglob("*.py"):
        used |= set(re.findall(r'"((?:dash|checks):[a-z_]+)"', path.read_text(encoding="utf-8")))
    assert used <= set(SUBSCRIBES) | set(EMITS), used - set(SUBSCRIBES) - set(EMITS)


def test_settings(entrypoint):
    fields = {_get(f, "key"): f for f in _get(entrypoint.manifest, "settings_schema")}
    assert set(fields) == {"interval_seconds", "max_parallel"}
    assert _get(fields["interval_seconds"], "default") == "30"
    assert _get(fields["max_parallel"], "default") == "10"


async def test_setup_wires_the_routes_and_the_bus(entrypoint, db):
    ctx = SetupCtx(entrypoint.manifest)
    entrypoint.setup(ctx)
    router, public = ctx.routers[0]
    assert public is False, "every target route needs a signed-in user"
    paths = {(route.path, tuple(sorted(route.methods))) for route in router.routes}
    assert paths == {
        ("/targets", ("GET",)),
        ("/targets/test", ("POST",)),
        ("/targets/{target_id}", ("PUT",)),
        ("/targets/{target_id}", ("DELETE",)),
    }
    assert {"db:connected", "plugin:settings_changed"} <= set(ctx.handlers)
    assert "connector_checks:start" in [name for name, _ in ctx.tasks]
    start = next(coro for name, coro in ctx.tasks if name == "connector_checks:start")
    await start
    await entrypoint._service.connector._ready
    await entrypoint._service.connector.stop()
    assert ("dash:hello", hello_payload(), False) in ctx.events
    for _name, coro in ctx.tasks:
        coro.close()


async def test_setup_applies_the_settings_and_teardown_says_bye(entrypoint, db):
    ctx = SetupCtx(entrypoint.manifest)
    entrypoint.setup(ctx)
    await next(coro for name, coro in ctx.tasks if name == "connector_checks:start")
    await entrypoint._service.connector._ready
    tuning = entrypoint._service.connector.tuning
    assert (tuning.interval, tuning.max_parallel) == (45.0, 3)
    await entrypoint.teardown(ctx)
    assert ("dash:bye", {"connector": "checks"}, False) in ctx.events
    for _name, coro in ctx.tasks:
        coro.close()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, (30.0, 10)),
        ({"interval_seconds": "abc", "max_parallel": ""}, (30.0, 10)),
        ({"interval_seconds": "1", "max_parallel": "0"}, (10.0, 1)),
        ({"interval_seconds": "99999", "max_parallel": "999"}, (3600.0, 50)),
        ({"interval_seconds": " 60 ", "max_parallel": "7"}, (60.0, 7)),
    ],
)
def test_settings_are_clamped(raw, expected):
    from app.logic.service import tuning_from_settings

    tuning = tuning_from_settings(raw)
    assert (tuning.interval, tuning.max_parallel) == expected


async def test_a_settings_change_reaches_the_running_checker(db):
    from app.logic.checker import Tuning
    from tests.support.stack import make_stack

    stack = await make_stack(tuning=Tuning(interval=99.0, max_parallel=4))
    stack.ctx.settings = {"interval_seconds": "20", "max_parallel": "2"}
    await stack.service.apply_settings()
    assert (stack.connector.tuning.interval, stack.connector.tuning.max_parallel) == (20.0, 2)
    assert stack.connector.tuning.linger == Tuning().linger, "only the two settings change"
    await stack.stop()


async def test_health_is_cheap_and_standby_is_healthy(entrypoint, db):
    assert (await entrypoint.health(None)).status == "unknown"
    ctx = SetupCtx(entrypoint.manifest)
    entrypoint.setup(ctx)
    service = entrypoint._service
    assert (await entrypoint.health(None)).details["reason"] == "table_not_initialized"
    service.db_ready = True
    service.connector.start()
    await service.connector._ready
    health = await entrypoint.health(None)
    assert health.status == "ok" and health.details == {"targets": 0, "wanted": 0, "probing": False}
    queries = []
    from sqlalchemy import event

    event.listen(db.engine, "before_cursor_execute", lambda *a: queries.append(a))
    for _ in range(3):
        await entrypoint.health(None)
    assert queries == [], "health() runs no query"
    db.is_connected = False
    assert (await entrypoint.health(None)).details["reason"] == "db_unavailable"
    await service.connector.stop()
    for _name, coro in ctx.tasks:
        coro.close()


def test_locales_have_the_same_keys_and_cover_the_settings():
    def flat(tree, prefix=""):
        for key, value in tree.items():
            if isinstance(value, dict):
                yield from flat(value, f"{prefix}{key}.")
            else:
                yield f"{prefix}{key}"

    en = json.loads((REPO_ROOT / "locales" / "connector_checks.en.json").read_text(encoding="utf-8"))
    de = json.loads((REPO_ROOT / "locales" / "connector_checks.de.json").read_text(encoding="utf-8"))
    assert set(flat(en)) == set(flat(de))
    assert {"settings.interval_seconds.label", "settings.max_parallel.label"} <= set(flat(en))


def test_requirements_are_plain_specifiers():
    for line in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        assert not line or line.startswith("#"), "the connector needs no package of its own"


@pytest.mark.skipif(not HAVE_CORE, reason="needs a core on the path (PYTHONPATH=<core>/app)")
def test_manifest_validates_against_the_real_core(entrypoint):
    assert entrypoint.manifest.kind == "connector"
    assert entrypoint.manifest.dependencies[0].id == "lyndrix.plugin.extended_dashboards"
