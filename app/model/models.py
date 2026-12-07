"""The connector's one table: the probe targets. Timestamps are naive UTC; the API speaks epoch seconds."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TABLE_TARGETS = "checks_connector_targets"


class _Base(DeclarativeBase):
    """Own metadata: ``create_all`` touches only this plugin's table."""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def epoch(value: datetime | None) -> int | None:
    return None if value is None else int(value.replace(tzinfo=UTC).timestamp())


class TargetRow(_Base):
    __tablename__ = TABLE_TARGETS

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    # "group" is a reserved word in SQL.
    group_label: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    verify_tls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
