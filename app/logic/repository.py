"""Synchronous target storage. Callers run these in ``asyncio.to_thread``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select

from ..model import limits
from ..model.database import get_session, retry_write
from ..model.models import TargetRow, epoch, utcnow


class CapReached(Exception):
    """Creating one more target would exceed ``limits.MAX_TARGETS``."""


@dataclass(frozen=True)
class TargetRecord:
    id: str
    name: str
    url: str
    group: str
    verify_tls: bool
    created_at: int
    updated_at: int


def _record(row: TargetRow) -> TargetRecord:
    return TargetRecord(
        id=row.id,
        name=row.name,
        url=row.url,
        group=row.group_label or "",
        verify_tls=bool(row.verify_tls),
        created_at=epoch(row.created_at) or 0,
        updated_at=epoch(row.updated_at) or 0,
    )


def list_targets() -> list[TargetRecord]:
    with get_session() as session:
        return [_record(row) for row in session.scalars(select(TargetRow).order_by(TargetRow.id))]


def get_target(target_id: str) -> TargetRecord | None:
    with get_session() as session:
        row = session.get(TargetRow, target_id)
        return None if row is None else _record(row)


def save_target(target_id: str, fields: dict[str, Any]) -> tuple[bool, TargetRecord]:
    """Create or update one target in one short transaction. ``fields`` may hold ``name``, ``url``, ``group``,
    ``verify_tls``. Returns (created, record). Raises ``CapReached`` when a new target would be number 201."""

    def _write() -> tuple[bool, TargetRecord]:
        with get_session() as session:
            row = session.get(TargetRow, target_id)
            created = row is None
            now = utcnow()
            if row is None:
                if (session.scalar(select(func.count()).select_from(TargetRow)) or 0) >= limits.MAX_TARGETS:
                    raise CapReached
                row = TargetRow(
                    id=target_id,
                    name=fields["name"],
                    url=fields["url"],
                    created_at=now,
                    group_label="",
                    verify_tls=False,
                )
                session.add(row)
            for key, value in fields.items():
                setattr(row, "group_label" if key == "group" else key, value)
            row.updated_at = now
            session.commit()
            return created, _record(row)

    return retry_write(_write)


def delete_target(target_id: str) -> bool:
    def _write() -> bool:
        with get_session() as session:
            row = session.get(TargetRow, target_id)
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    return retry_write(_write)
