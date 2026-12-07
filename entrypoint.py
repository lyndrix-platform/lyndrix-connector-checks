"""lyndrix-connector-checks — the online check ("is it reachable?") for Extended Dashboards.

A connector plugin: it talks to the Extended Dashboards host only over the event bus (``dash:*`` topics, see the
host's ``docs/connector-contract.md``) and has no UI of its own. The targets to check (address, name, group) are
defined here, by an administrator, through this plugin's ``/targets`` routes — never in a dashboard.

Architecture
------------
  app/model/limits.py      — every bound in one place
  app/model/urls.py        — validation of an address, the forbidden-address rule
  app/model/states.py      — the entity a target becomes, when a new state is worth sending
  app/model/models.py      — the targets table
  app/model/database.py    — DDL under the core's bootstrap lock, sessions
  app/logic/repository.py  — synchronous target storage
  app/logic/targets.py     — target rules and the views the routes return
  app/logic/netguard.py    — name resolution with the address check
  app/logic/probe.py       — one check: a plain GET, no redirects, status line only
  app/logic/checker.py     — demand, schedule, cache, phases
  app/logic/connector.py   — the bus side
  app/api/router.py        — /targets routes

Bus (in process only, never relayed except ``checks:targets_changed``)
----------------------------------------------------------------------
  dash:discover/want/call/query ← host;  dash:hello/accounts/bye/status/state/call_result/query_result → host.
  ``checks:targets_changed`` goes to the other core instances (``cluster=True``): they re-read the targets from the
  shared database.

Cluster
-------
``placement="any"``: every instance runs the connector and probes only what its own host wants (a probe is cheap,
and a probe by the leader would not serve the browsers connected to another instance). Targets are in the shared
database. Bootstrap DDL runs under the core bootstrap lock.
"""

import time

from core.api import ModuleManifest, PluginHealthStatus, db_instance

from .app.api.router import build_router
from .app.logic.connector import EMITS, I18N_NAMESPACE, SUBSCRIBES
from .app.logic.service import ConnectorService

PLUGIN_ID = "lyndrix.connector.checks"
HOST_PLUGIN_ID = "lyndrix.plugin.extended_dashboards"

manifest = ModuleManifest(
    # id and version stay string literals: the core's installer reads both
    # statically from this file (identity check, recorded version).
    id="lyndrix.connector.checks",
    name="Online Checks Connector",
    version="0.1.0",
    description=(
        "Tells Extended Dashboards whether servers and applications answer. The targets are defined here by an "
        "administrator; a dashboard only shows the result (reachable or not), never the address."
    ),
    author="Lyndrix",
    icon="monitor_heart",
    type="PLUGIN",
    kind="connector",
    tags=["monitoring", "dashboard"],
    min_core_version="1.13.0",
    # The host declares the contract; without it this plugin loads and stays idle.
    dependencies=[{"id": HOST_PLUGIN_ID, "version_constraint": ">=0.1.0"}],
    # No target exists after the install: they are defined first.
    auto_enable_on_install=False,
    repo_url="https://github.com/lyndrix-platform/lyndrix-connector-checks",
    placement="any",
    i18n_namespace=I18N_NAMESPACE,
    settings_schema=[
        {
            "key": "interval_seconds",
            "label": "Check interval (seconds)",
            "kind": "int",
            "default": "30",
            "category": "Probing",
            "description": "How often a target is checked while a dashboard shows it (10-3600).",
        },
        {
            "key": "max_parallel",
            "label": "Parallel checks per instance",
            "kind": "int",
            "default": "10",
            "category": "Probing",
            "description": "How many targets one core instance checks at the same time (1-50).",
        },
    ],
    permissions={
        "subscribe": ["db:connected", "plugin:settings_changed", *SUBSCRIBES],
        "emit": list(EMITS),
    },
    custom_permissions=[
        {
            "id": "targets.manage",
            "label": "Manage online check targets",
            "description": "Create, change, test and delete the targets (addresses) the connector checks.",
            "icon": "dns",
        },
    ],
    roles=[
        {
            "id": "admin",
            "label": "Online Checks Administrator",
            "permissions": [f"plugin:{PLUGIN_ID}:targets.manage"],
            "auto_map_groups": ["INT_ADMIN"],
            "description": "Manage the targets of the online checks.",
        },
    ],
)

# One per plugin load.
_service: ConnectorService | None = None


# ── Health ────────────────────────────────────────────────────────────────────


async def health(ctx) -> PluginHealthStatus:
    """Cheap: no database query, no network. An instance without demand probes nothing, which is healthy."""
    start = time.perf_counter()
    service = _service
    if service is None:
        return PluginHealthStatus(status="unknown", details={"reason": "not_set_up"})
    if not db_instance.is_connected:
        return PluginHealthStatus(status="error", details={"reason": "db_unavailable"})
    if not service.db_ready:
        return PluginHealthStatus(status="error", details={"reason": "table_not_initialized"})
    return PluginHealthStatus(
        status="ok",
        details=service.connector.health_details(),
        latency_ms=round((time.perf_counter() - start) * 1000, 1),
    )


# ── Setup ─────────────────────────────────────────────────────────────────────


def setup(ctx):
    global _service
    ctx.log.info("Online checks connector: setup started")
    _service = service = ConnectorService(ctx)
    ctx.register_routes(build_router(service.targets))

    async def _start():
        service.connector.start()
        await service.apply_settings()

    ctx.create_task(_start(), name="connector_checks:start")

    async def _init(reason):
        await service.init_db(reason)

    if db_instance.is_connected:
        ctx.create_task(_init("DB already connected"), name="connector_checks:db_init")

    @ctx.subscribe("db:connected")
    async def _on_db_connected(payload):
        await _init("db:connected")

    @ctx.subscribe("plugin:settings_changed")
    async def _on_settings_changed(payload):
        if isinstance(payload, dict) and payload.get("plugin_id") == PLUGIN_ID:
            await service.apply_settings()

    ctx.log.info("Online checks connector: setup complete")


async def teardown(ctx):
    global _service
    service, _service = _service, None
    if service is not None:
        await service.connector.stop()
