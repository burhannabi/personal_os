"""Repository for Chunk persistence and PostgreSQL Full-Text Search (FTS)."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, case, delete, func, literal_column, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.models import ChunkCandidate
from app.models.document import Chunk, Document, DocumentVersion


@dataclass(frozen=True, slots=True)
class LexicalHit:
    """Internal search hit containing Chunk ORM entity plus document provenance."""

    chunk: Chunk
    document_title: str
    source_type: str
    project_id: UUID | None
    is_confidential: bool
    current_version: int
    score: float


_TOKEN_EXTRACT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,}")
_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "before",
        "between",
        "could",
        "does",
        "from",
        "have",
        "into",
        "more",
        "should",
        "tell",
        "that",
        "their",
        "there",
        "these",
        "this",
        "what",
        "when",
        "where",
        "which",
        "with",
        "would",
        "your",
    }
)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_relaxed_terms(query: str) -> list[str]:
    seen: list[str] = []
    for tok in _TOKEN_EXTRACT_RE.findall(query):
        low = tok.lower()
        if len(low) >= 2 and low not in _STOPWORDS and low not in seen:
            seen.append(low)
    return seen[:12]


def build_snippet(content: str, query: str, *, max_len: int = 260) -> str:
    """Extract a clean focused excerpt centered around the first matching query term."""
    clean = " ".join(content.split())
    if len(clean) <= max_len:
        return clean

    terms = [t for t in re.split(r"\s+", query.strip()) if len(t) >= 2]
    lowered = clean.lower()
    hit_idx = -1
    for term in terms:
        pos = lowered.find(term.lower())
        if pos != -1:
            hit_idx = pos
            break

    if hit_idx == -1:
        return f"{clean[: max_len - 3].rstrip()}..."

    half = max_len // 2
    start = max(0, hit_idx - half)
    end = min(len(clean), start + max_len)
    if start > 0:
        space = clean.find(" ", start)
        if 0 < space - start < 25:
            start = space + 1
    excerpt = clean[start:end].strip()
    if start > 0:
        excerpt = f"...{excerpt}"
    if end < len(clean):
        excerpt = f"{excerpt}..."
    return excerpt


class ChunkRepository:
    """Data-access operations for parsed document chunks and lexical FTS queries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace_document_chunks(
        self,
        *,
        document_id: UUID,
        document_version_id: UUID,
        access_scope: str,
        candidates: list[ChunkCandidate],
    ) -> list[Chunk]:
        """Atomically replace all chunks for document_id and compute PostgreSQL tsvectors."""
        await self._session.execute(delete(Chunk).where(Chunk.document_id == document_id))

        created: list[Chunk] = []
        for cand in candidates:
            section_vec = func.setweight(
                func.to_tsvector("english", func.coalesce(cand.section or "", "")),
                literal_column("'A'::\"char\""),
            )
            body_vec = func.setweight(
                func.to_tsvector("english", cand.content),
                literal_column("'B'::\"char\""),
            )
            chunk = Chunk(
                document_id=document_id,
                document_version_id=document_version_id,
                chunk_index=cand.chunk_index,
                section=cand.section,
                page_start=cand.page_start,
                page_end=cand.page_end,
                content=cand.content,
                metadata_json=cand.metadata_json,
                access_scope=access_scope,
                search_vector=section_vec.op("||")(body_vec),
            )
            self._session.add(chunk)
            created.append(chunk)

        await self._session.flush()
        return created

    async def delete_document_chunks(self, *, document_id: UUID) -> None:
        """Remove all chunks belonging to document_id."""
        await self._session.execute(delete(Chunk).where(Chunk.document_id == document_id))
        await self._session.flush()

    async def update_document_scope(
        self,
        *,
        document_id: UUID,
        access_scope: str,
        project_id: UUID | None,
    ) -> None:
        """Synchronize chunk access_scope and project metadata after document metadata changes."""
        await self._session.execute(
            update(Chunk).where(Chunk.document_id == document_id).values(access_scope=access_scope)
        )
        rows = (
            (await self._session.execute(select(Chunk).where(Chunk.document_id == document_id)))
            .scalars()
            .all()
        )
        for chunk in rows:
            updated_meta = dict(chunk.metadata_json)
            updated_meta["project_id"] = str(project_id) if project_id else None
            chunk.metadata_json = updated_meta
        await self._session.flush()

    async def list_for_document(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Chunk], int]:
        """List chunks for a user-owned non-deleted document ordered by chunk_index."""
        filters = [
            Chunk.document_id == document_id,
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
        ]
        count_stmt = (
            select(func.count())
            .select_from(Chunk)
            .join(Document, Chunk.document_id == Document.id)
            .where(*filters)
        )
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Chunk)
            .join(Document, Chunk.document_id == Document.id)
            .where(*filters)
            .order_by(Chunk.chunk_index.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total

    def _build_scope_date_filters(
        self,
        *,
        project_id: UUID | None,
        source_type: str | None,
        include_confidential: bool,
        date_from: datetime | None,
        date_to: datetime | None,
    ) -> list[ColumnElement[bool]]:
        extra: list[ColumnElement[bool]] = []
        if project_id is not None:
            extra.append(Document.project_id == project_id)
        if source_type is not None:
            extra.append(Document.source_type == source_type)
        if not include_confidential:
            extra.append(Document.is_confidential.is_(False))
        if date_from is not None:
            aware_from = (
                date_from.replace(tzinfo=UTC)
                if date_from.tzinfo is None
                else date_from.astimezone(UTC)
            )
            extra.append(Document.created_at >= aware_from)
        if date_to is not None:
            aware_to = (
                date_to.replace(tzinfo=UTC) if date_to.tzinfo is None else date_to.astimezone(UTC)
            )
            extra.append(Document.created_at <= aware_to)
        return extra

    async def search_lexical(
        self,
        *,
        user_id: UUID,
        query: str,
        project_id: UUID | None = None,
        source_type: str | None = None,
        include_confidential: bool = True,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        relaxed_or: bool = False,
        limit: int = 10,
    ) -> list[LexicalHit]:
        """Search indexed chunks using PostgreSQL FTS ranking plus exact-identifier boost."""
        cleaned_query = query.strip()
        if not cleaned_query:
            return []

        strict_tsq = func.websearch_to_tsquery("english", cleaned_query)
        strict_match = Chunk.search_vector.op("@@")(strict_tsq)
        escaped = _escape_like(cleaned_query)
        exact_match = or_(
            Chunk.content.ilike(f"%{escaped}%", escape="\\"),
            Chunk.section.ilike(f"%{escaped}%", escape="\\"),
        )

        terms = _extract_relaxed_terms(cleaned_query)
        if relaxed_or and terms:
            or_query_text = " OR ".join(terms)
            relaxed_tsq = func.websearch_to_tsquery("english", or_query_text)
            relaxed_match = Chunk.search_vector.op("@@")(relaxed_tsq)
            term_ilikes = [
                or_(
                    Chunk.content.ilike(f"%{_escape_like(t)}%", escape="\\"),
                    Chunk.section.ilike(f"%{_escape_like(t)}%", escape="\\"),
                )
                for t in terms
            ]
            match_expr = or_(strict_match, relaxed_match, exact_match, *term_ilikes)
            score_expr = (
                case(
                    (strict_match, func.ts_rank_cd(Chunk.search_vector, strict_tsq)),
                    else_=0.0,
                )
                + case(
                    (relaxed_match, 0.5 * func.ts_rank_cd(Chunk.search_vector, relaxed_tsq)),
                    else_=0.0,
                )
                + case((exact_match, 0.35), else_=0.0)
                + sum((case((cond, 0.05), else_=0.0) for cond in term_ilikes), 0.0)
            )
        else:
            match_expr = or_(strict_match, exact_match)
            score_expr = case(
                (strict_match, func.ts_rank_cd(Chunk.search_vector, strict_tsq)),
                else_=0.0,
            ) + case((exact_match, 0.35), else_=0.0)

        filters: list[ColumnElement[bool]] = [
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
            DocumentVersion.is_current.is_(True),
            match_expr,
            *self._build_scope_date_filters(
                project_id=project_id,
                source_type=source_type,
                include_confidential=include_confidential,
                date_from=date_from,
                date_to=date_to,
            ),
        ]

        stmt = (
            select(
                Chunk,
                Document.title,
                Document.source_type,
                Document.project_id,
                Document.is_confidential,
                DocumentVersion.version,
                score_expr.label("score"),
            )
            .join(Document, Chunk.document_id == Document.id)
            .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
            .where(*filters)
            .order_by(score_expr.desc(), Chunk.chunk_index.asc())
            .limit(limit)
        )

        rows = (await self._session.execute(stmt)).all()
        return [
            LexicalHit(
                chunk=row[0],
                document_title=str(row[1]),
                source_type=str(row[2]),
                project_id=row[3],
                is_confidential=bool(row[4]),
                current_version=int(row[5]),
                score=round(float(row[6]), 4),
            )
            for row in rows
        ]

    async def get_hits_by_chunk_ids(
        self,
        *,
        chunk_ids: list[UUID],
        user_id: UUID,
        project_id: UUID | None = None,
        source_type: str | None = None,
        include_confidential: bool = True,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> dict[UUID, LexicalHit]:
        """Hydrate canonical chunk and document metadata for a set of chunk IDs."""
        if not chunk_ids:
            return {}

        filters: list[ColumnElement[bool]] = [
            Chunk.id.in_(chunk_ids),
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
            DocumentVersion.is_current.is_(True),
            *self._build_scope_date_filters(
                project_id=project_id,
                source_type=source_type,
                include_confidential=include_confidential,
                date_from=date_from,
                date_to=date_to,
            ),
        ]

        stmt = (
            select(
                Chunk,
                Document.title,
                Document.source_type,
                Document.project_id,
                Document.is_confidential,
                DocumentVersion.version,
            )
            .join(Document, Chunk.document_id == Document.id)
            .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
            .where(*filters)
        )
        rows = (await self._session.execute(stmt)).all()
        return {
            row[0].id: LexicalHit(
                chunk=row[0],
                document_title=str(row[1]),
                source_type=str(row[2]),
                project_id=row[3],
                is_confidential=bool(row[4]),
                current_version=int(row[5]),
                score=0.0,
            )
            for row in rows
        }
