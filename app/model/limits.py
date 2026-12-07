"""Every bound the connector enforces, in one place.

The bus numbers mirror the host's connector contract (``docs/connector-contract.md`` of the Extended Dashboards
plugin): what exceeds a limit there is dropped, so this connector never sends it in the first place.
"""

from __future__ import annotations

import re

CONNECTOR_NAME = "checks"
PLUGIN_ID = "lyndrix.connector.checks"
HOST_PLUGIN_ID = "lyndrix.plugin.extended_dashboards"
# A connector without ``account_schema`` has exactly this one shared account.
ACCOUNT_ID = "default"

# ── Identifiers ──────────────────────────────────────────────────────────────

TARGET_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
ENTITY_DOMAIN = "binary_sensor"
ENTITY_PREFIX = f"{ENTITY_DOMAIN}."
ENTITY_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_]+$")
MAX_ENTITY_ID = 255

# ── Targets ──────────────────────────────────────────────────────────────────

MAX_TARGETS = 200
MAX_NAME = 80
MAX_GROUP = 40
MAX_URL = 500
MAX_ERROR_TEXT = 200

# ── Probing ──────────────────────────────────────────────────────────────────

PROBE_TIMEOUT_SECONDS = 4.0
ADDRESS_CHECK_TIMEOUT_SECONDS = 3.0  # name resolution when a target is saved
MAX_STATUS_LINE = 1024  # the only part of the answer that is read
DEFAULT_INTERVAL_SECONDS = 30
INTERVAL_RANGE = (10, 3600)
DEFAULT_MAX_PARALLEL = 10
MAX_PARALLEL_RANGE = (1, 50)
JITTER = 0.1  # +- share of the interval
# A shown result older than this many intervals counts as "unknown" (nothing probes while nobody looks).
STALE_AFTER_INTERVALS = 2

# ── Bus ──────────────────────────────────────────────────────────────────────

LINGER_SECONDS = 60.0  # the contract's grace period after the last demand
BATCH_INTERVAL_SECONDS = 0.1
MAX_ENTITIES_PER_ACCOUNT = 2000
MAX_STATES_PER_QUERY = 50
QUERY_BUDGET_SECONDS = 8.0  # a ``states`` query answers within this, the contract allows 10 s

# ── Routes ───────────────────────────────────────────────────────────────────

MAX_BODY_BYTES = 8 * 1024


def entity_id(target_id: str) -> str:
    return f"{ENTITY_PREFIX}{target_id}"


def target_of(entity: str) -> str | None:
    """The target id of ``binary_sensor.<id>``, or ``None`` for any other entity id."""
    if entity.startswith(ENTITY_PREFIX) and TARGET_ID_RE.fullmatch(entity[len(ENTITY_PREFIX) :]):
        return entity[len(ENTITY_PREFIX) :]
    return None


def valid_entity_id(value: object) -> bool:
    return isinstance(value, str) and len(value) <= MAX_ENTITY_ID and ENTITY_RE.fullmatch(value) is not None
