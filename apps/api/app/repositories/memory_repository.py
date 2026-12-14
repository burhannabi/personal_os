"""Repository for canonical Memory and MemoryEvidence persistence and querying."""

import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.memory import Memory, MemoryEvidence

_WORD_RE = re.compile(r"[a-z0-9]{3,}")


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MemoryRepository:
    """Data-access layer for structured long-term memories and provenance evidence."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        memory_type: str | None = None,
        status: str | None = None,
        project_id: UUID | None = None,
        include_confidential: bool = True,
        query_text: str | None = None,
        valid_at: datetime | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        """List memories owned by user_id with optional facet, search, and bitemporal filters."""
        filters: list[ColumnElement[bool]] = [
            Memory.user_id == user_id,
            Memory.deleted_at.is_(None),
        ]
        if memory_type:
            filters.append(Memory.memory_type == memory_type)
        if status:
            filters.append(Memory.status == status)
        if project_id is not None:
            filters.append(Memory.project_id == project_id)
        if not include_confidential:
            filters.append(Memory.is_confidential.is_(False))
        if query_text and query_text.strip():
            escaped = _escape_like(query_text.strip())
            pattern = f"%{escaped}%"
            filters.append(
                or_(
                    Memory.content.ilike(pattern, escape="\\"),
                    Memory.subject.ilike(pattern, escape="\\"),
                    Memory.predicate.ilike(pattern, escape="\\"),
                    Memory.object.ilike(pattern, escape="\\"),
                )
            )
        if valid_at is not None:
            aware = (
                valid_at.replace(tzinfo=UTC)
                if valid_at.tzinfo is None
                else valid_at.astimezone(UTC)
            )
            filters.append(Memory.valid_from <= aware)
            filters.append(or_(Memory.valid_until.is_(None), Memory.valid_until >= aware))

        count_stmt = select(func.count()).select_from(Memory).where(*filters)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Memory)
            .execution_options(populate_existing=True)
            .options(selectinload(Memory.evidence))
            .where(*filters)
            .order_by(Memory.updated_at.desc(), Memory.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_by_id_for_user(
        self,
        *,
        memory_id: UUID,
        user_id: UUID,
    ) -> Memory | None:
        """Fetch a user-owned non-deleted memory including provenance evidence."""
        stmt = (
            select(Memory)
            .execution_options(populate_existing=True)
            .options(selectinload(Memory.evidence))
            .where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.deleted_at.is_(None),
            )
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_many_by_ids_for_user(
        self,
        *,
        memory_ids: list[UUID],
        user_id: UUID,
    ) -> list[Memory]:
        """Fetch user-owned non-deleted memories matching memory_ids."""
        if not memory_ids:
            return []
        stmt = (
            select(Memory)
            .execution_options(populate_existing=True)
            .options(selectinload(Memory.evidence))
            .where(
                Memory.id.in_(memory_ids),
                Memory.user_id == user_id,
                Memory.deleted_at.is_(None),
            )
            .order_by(Memory.created_at.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def find_active_conflicts(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None,
        subject: str,
        predicate: str,
    ) -> list[Memory]:
        """Find active memories sharing canonical (subject, predicate) within scope."""
        filters: list[ColumnElement[bool]] = [
            Memory.user_id == user_id,
            Memory.deleted_at.is_(None),
            Memory.status == "active",
            func.lower(Memory.subject) == subject.strip().lower(),
            func.lower(Memory.predicate) == predicate.strip().lower(),
        ]
        if project_id is not None:
            filters.append(or_(Memory.project_id == project_id, Memory.project_id.is_(None)))
        else:
            filters.append(Memory.project_id.is_(None))

        stmt = (
            select(Memory)
            .execution_options(populate_existing=True)
            .options(selectinload(Memory.evidence))
            .where(*filters)
            .order_by(Memory.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def search_active_for_chat(
        self,
        *,
        user_id: UUID,
        query: str,
        project_id: UUID | None = None,
        include_confidential: bool = False,
        limit: int = 6,
    ) -> list[Memory]:
        """Retrieve relevant active memories matching prompt keywords or active project scope."""
        now = datetime.now(UTC)
        filters: list[ColumnElement[bool]] = [
            Memory.user_id == user_id,
            Memory.deleted_at.is_(None),
            Memory.status == "active",
            Memory.valid_from <= now,
            or_(Memory.valid_until.is_(None), Memory.valid_until >= now),
        ]
        if project_id is not None:
            filters.append(or_(Memory.project_id == project_id, Memory.project_id.is_(None)))
        if not include_confidential:
            filters.append(Memory.is_confidential.is_(False))

        stmt = (
            select(Memory)
            .execution_options(populate_existing=True)
            .options(selectinload(Memory.evidence))
            .where(*filters)
            .order_by(Memory.confidence.desc(), Memory.updated_at.desc())
            .limit(40)
        )
        candidates = list((await self._session.execute(stmt)).scalars().all())
        if not candidates:
            return []

        q_words = set(_WORD_RE.findall(query.lower()))
        scored: list[tuple[float, Memory]] = []
        for mem in candidates:
            mem_words = set(
                _WORD_RE.findall(
                    f"{mem.subject} {mem.predicate} {mem.object} {mem.content}".lower()
                )
            )
            overlap = len(q_words & mem_words)
            proj_bonus = 0.5 if project_id is not None and mem.project_id == project_id else 0.0
            if overlap > 0 or proj_bonus > 0:
                scored.append((overlap * 2.0 + proj_bonus + mem.confidence, mem))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [pair[1] for pair in scored[:limit]]

    async def create_memory(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None,
        memory_type: str,
        subject: str,
        predicate: str,
        object_value: str,
        content: str,
        confidence: float,
        status: str,
        source_type: str,
        valid_from: datetime | None = None,
        is_confidential: bool = False,
        retention_policy: str = "retain",
        consolidated_from_json: list[str] | None = None,
    ) -> Memory:
        """Create and flush a new canonical Memory record."""
        mem = Memory(
            user_id=user_id,
            project_id=project_id,
            memory_type=memory_type,
            subject=subject,
            predicate=predicate,
            object=object_value,
            content=content,
            confidence=confidence,
            status=status,
            source_type=source_type,
            valid_from=valid_from or datetime.now(UTC),
            is_confidential=is_confidential,
            retention_policy=retention_policy,
            consolidated_from_json=consolidated_from_json,
            last_verified_at=datetime.now(UTC) if status == "active" else None,
        )
        self._session.add(mem)
        await self._session.flush()
        return mem

    async def add_evidence(
        self,
        *,
        memory_id: UUID,
        source_id: UUID | None = None,
        document_id: UUID | None = None,
        chunk_id: UUID | None = None,
        message_id: UUID | None = None,
        evidence_location: str | None = None,
        excerpt: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> MemoryEvidence:
        """Attach an auditable provenance evidence link to a Memory record."""
        ev = MemoryEvidence(
            memory_id=memory_id,
            source_id=source_id,
            document_id=document_id,
            chunk_id=chunk_id,
            message_id=message_id,
            evidence_location=evidence_location,
            excerpt=excerpt,
            metadata_json=metadata_json,
        )
        self._session.add(ev)
        await self._session.flush()
        return ev

    async def delete_memory(self, memory: Memory) -> None:
        """Delete individual memory and cascading memory_evidence rows."""
        await self._session.delete(memory)
        await self._session.flush()

    async def delete_all_for_user(self, *, user_id: UUID) -> int:
        """Delete all memories owned by user_id (cascades memory_evidence) and return count."""
        count_stmt = select(func.count()).select_from(Memory).where(Memory.user_id == user_id)
        total = int((await self._session.execute(count_stmt)).scalar_one())
        await self._session.execute(delete(Memory).where(Memory.user_id == user_id))
        await self._session.flush()
        return total
