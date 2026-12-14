"""External connector and tracked source models."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Connector(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Configured external or local connector integration."""

    __tablename__ = "connectors"

    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    permission_scope: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="connected", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Source(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Remote or local source item linked to a connector."""

    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("connector_id", "external_id"),)

    connector_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("connectors.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    remote_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    access_policy: Mapped[str] = mapped_column(String(64), default="private", nullable=False)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
