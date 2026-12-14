"""Async SQLAlchemy PostgreSQL checkpoint saver for LangGraph workflows."""

import random
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.base import SerializerProtocol
from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.action import AgentCheckpoint, AgentCheckpointWrite


class PostgresAgentCheckpointer(BaseCheckpointSaver[str]):
    """Persists LangGraph thread state and HITL interrupt checkpoints in PostgreSQL."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self._session_factory = session_factory

    def get_next_version(self, current: str | None, channel: None) -> str:
        """Generate monotonically increasing sortable string channel versions."""
        current_v = 0 if current is None else int(current.split(".")[0])
        return f"{current_v + 1:032}.{random.random():016}"  # noqa: S311

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        """Load either the specified checkpoint or the newest checkpoint for thread_id."""
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        requested_id = get_checkpoint_id(config)

        async with self._session_factory() as session:
            stmt = select(AgentCheckpoint).where(
                AgentCheckpoint.thread_id == thread_id,
                AgentCheckpoint.checkpoint_ns == checkpoint_ns,
            )
            if requested_id is not None:
                stmt = stmt.where(AgentCheckpoint.checkpoint_id == requested_id)
            else:
                stmt = stmt.order_by(desc(AgentCheckpoint.checkpoint_id)).limit(1)

            row = await session.scalar(stmt)
            if row is None:
                return None

            writes_stmt = (
                select(AgentCheckpointWrite)
                .where(
                    AgentCheckpointWrite.thread_id == thread_id,
                    AgentCheckpointWrite.checkpoint_ns == checkpoint_ns,
                    AgentCheckpointWrite.checkpoint_id == row.checkpoint_id,
                )
                .order_by(AgentCheckpointWrite.task_id, AgentCheckpointWrite.idx)
            )
            write_rows = (await session.scalars(writes_stmt)).all()

        checkpoint_obj: Checkpoint = self.serde.loads_typed(
            (row.checkpoint_type, row.checkpoint_blob)
        )
        metadata_obj: CheckpointMetadata = self.serde.loads_typed(
            (row.metadata_type, row.metadata_blob)
        )
        pending_writes = [
            (
                w.task_id,
                w.channel,
                self.serde.loads_typed((w.value_type, w.value_blob)),
            )
            for w in write_rows
        ]
        parent_config: RunnableConfig | None = (
            {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        resolved_config: RunnableConfig = {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": row.checkpoint_id,
            }
        }
        return CheckpointTuple(
            config=resolved_config,
            checkpoint=checkpoint_obj,
            metadata=metadata_obj,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        """Yield persisted checkpoints matching optional thread/filter criteria."""
        async with self._session_factory() as session:
            stmt = select(AgentCheckpoint).order_by(desc(AgentCheckpoint.checkpoint_id))
            if config is not None:
                configurable = config.get("configurable", {})
                if "thread_id" in configurable:
                    stmt = stmt.where(AgentCheckpoint.thread_id == str(configurable["thread_id"]))
                if "checkpoint_ns" in configurable:
                    stmt = stmt.where(
                        AgentCheckpoint.checkpoint_ns == str(configurable["checkpoint_ns"])
                    )
                if ckpt_id := get_checkpoint_id(config):
                    stmt = stmt.where(AgentCheckpoint.checkpoint_id == ckpt_id)
            if before is not None:
                before_id = get_checkpoint_id(before)
                if before_id is not None:
                    stmt = stmt.where(AgentCheckpoint.checkpoint_id < before_id)
            if limit is not None:
                stmt = stmt.limit(limit)

            rows = (await session.scalars(stmt)).all()

        for row in rows:
            metadata_obj: CheckpointMetadata = self.serde.loads_typed(
                (row.metadata_type, row.metadata_blob)
            )
            if filter and not all(metadata_obj.get(k) == v for k, v in filter.items()):
                continue
            checkpoint_obj: Checkpoint = self.serde.loads_typed(
                (row.checkpoint_type, row.checkpoint_blob)
            )
            parent_config: RunnableConfig | None = (
                {
                    "configurable": {
                        "thread_id": row.thread_id,
                        "checkpoint_ns": row.checkpoint_ns,
                        "checkpoint_id": row.parent_checkpoint_id,
                    }
                }
                if row.parent_checkpoint_id
                else None
            )
            yield CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": row.thread_id,
                        "checkpoint_ns": row.checkpoint_ns,
                        "checkpoint_id": row.checkpoint_id,
                    }
                },
                checkpoint=checkpoint_obj,
                metadata=metadata_obj,
                parent_config=parent_config,
                pending_writes=[],
            )

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """Persist a new LangGraph checkpoint snapshot into PostgreSQL."""
        del new_versions
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        parent_checkpoint_id = configurable.get("checkpoint_id")

        ckpt_type, ckpt_blob = self.serde.dumps_typed(checkpoint)
        merged_metadata = get_checkpoint_metadata(config, metadata)
        meta_type, meta_blob = self.serde.dumps_typed(merged_metadata)

        async with self._session_factory() as session:
            existing = await session.scalar(
                select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == thread_id,
                    AgentCheckpoint.checkpoint_ns == checkpoint_ns,
                    AgentCheckpoint.checkpoint_id == checkpoint["id"],
                )
            )
            if existing is None:
                session.add(
                    AgentCheckpoint(
                        thread_id=thread_id,
                        checkpoint_ns=checkpoint_ns,
                        checkpoint_id=checkpoint["id"],
                        parent_checkpoint_id=(
                            str(parent_checkpoint_id) if parent_checkpoint_id else None
                        ),
                        checkpoint_type=ckpt_type,
                        checkpoint_blob=ckpt_blob,
                        metadata_type=meta_type,
                        metadata_blob=meta_blob,
                    )
                )
            else:
                existing.checkpoint_type = ckpt_type
                existing.checkpoint_blob = ckpt_blob
                existing.metadata_type = meta_type
                existing.metadata_blob = meta_blob
            await session.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        """Persist intermediate channel writes attached to an existing checkpoint."""
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = str(configurable["checkpoint_id"])

        async with self._session_factory() as session:
            for idx, (channel, value) in enumerate(writes):
                mapped_idx = WRITES_IDX_MAP.get(channel, idx)
                existing = await session.scalar(
                    select(AgentCheckpointWrite).where(
                        AgentCheckpointWrite.thread_id == thread_id,
                        AgentCheckpointWrite.checkpoint_ns == checkpoint_ns,
                        AgentCheckpointWrite.checkpoint_id == checkpoint_id,
                        AgentCheckpointWrite.task_id == task_id,
                        AgentCheckpointWrite.idx == mapped_idx,
                    )
                )
                if existing is not None and mapped_idx >= 0:
                    continue
                val_type, val_blob = self.serde.dumps_typed(value)
                if existing is None:
                    session.add(
                        AgentCheckpointWrite(
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint_id,
                            task_id=task_id,
                            idx=mapped_idx,
                            channel=channel,
                            value_type=val_type,
                            value_blob=val_blob,
                            task_path=task_path,
                        )
                    )
                else:
                    existing.value_type = val_type
                    existing.value_blob = val_blob
                    existing.channel = channel
                    existing.task_path = task_path
            await session.commit()

    async def adelete_thread(self, thread_id: str) -> None:
        """Remove all persisted checkpoints and pending writes for thread_id."""
        async with self._session_factory() as session:
            await session.execute(
                delete(AgentCheckpointWrite).where(AgentCheckpointWrite.thread_id == thread_id)
            )
            await session.execute(
                delete(AgentCheckpoint).where(AgentCheckpoint.thread_id == thread_id)
            )
            await session.commit()

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        """Synchronous checkpointer calls are intentionally unsupported in async runtime."""
        raise NotImplementedError("Use async LangGraph methods (ainvoke/astream).")

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        """Synchronous checkpointer calls are intentionally unsupported in async runtime."""
        raise NotImplementedError("Use async LangGraph methods (alist).")

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """Synchronous checkpointer calls are intentionally unsupported in async runtime."""
        raise NotImplementedError("Use async LangGraph methods (aput).")

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        """Synchronous checkpointer calls are intentionally unsupported in async runtime."""
        raise NotImplementedError("Use async LangGraph methods (aput_writes).")
