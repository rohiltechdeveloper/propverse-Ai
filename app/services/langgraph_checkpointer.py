"""Durable SQLAlchemy BaseCheckpointSaver for LangGraph (MySQL 8.0 & SQLite compatible).

Stores workflow checkpoints, serialized channel blobs, and pending writes in SQL
(`lg_checkpoints`, `lg_checkpoint_blobs`, `lg_checkpoint_writes`) while strictly
rejecting raw binary upload payloads (`file_bytes`, `raw_bytes`, `bytes`) in state.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
import random
from threading import RLock
from typing import Any, Optional

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    WRITES_IDX_MAP,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)
from sqlalchemy import desc
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.owner_manager_models import (
    LangGraphCheckpoint,
    LangGraphCheckpointBlob,
    LangGraphCheckpointWrite,
)


def _assert_no_raw_binary_in_state(obj: Any, path: str = "root") -> None:
    """Block raw document bytes from ever entering durable LangGraph SQL checkpoints."""
    if isinstance(obj, (bytes, bytearray)):
        raise ValueError(f"Raw binary payload is forbidden inside LangGraph checkpoint at '{path}'.")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if k in ("file_bytes", "raw_bytes") and v is not None:
                raise ValueError(f"Restricted byte field '{k}' forbidden in checkpoint at '{path}'.")
            _assert_no_raw_binary_in_state(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_raw_binary_in_state(item, f"{path}[{idx}]")


class SQLAlchemyCheckpointSaver(BaseCheckpointSaver[str]):
    """Persistent LangGraph checkpointer backed by SQLAlchemy (MySQL 8.0 InnoDB / SQLite)."""

    def __init__(
        self,
        engine: Engine,
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self._engine = engine
        self._session_factory = sessionmaker(
            bind=engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        # Synchronizes parallel LangGraph Send branch commits safely across SQLite StaticPool
        self._io_lock = RLock()

    def _new_session(self) -> Session:
        return self._session_factory()

    def _load_blobs(
        self,
        session: Session,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> dict[str, Any]:
        if not versions:
            return {}
        result: dict[str, Any] = {}
        rows = (
            session.query(LangGraphCheckpointBlob)
            .filter(
                LangGraphCheckpointBlob.thread_id == thread_id,
                LangGraphCheckpointBlob.checkpoint_ns == checkpoint_ns,
                LangGraphCheckpointBlob.channel.in_(list(versions.keys())),
            )
            .all()
        )
        by_key = {(r.channel, r.version): r for r in rows}
        for channel, ver in versions.items():
            row = by_key.get((channel, str(ver)))
            if row is None or row.value_type == "empty":
                continue
            result[channel] = self.serde.loads_typed((row.value_type, bytes(row.value_blob)))
        return result

    def _load_ordered_writes(
        self,
        session: Session,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, tuple[str, bytes], str]]:
        rows = (
            session.query(LangGraphCheckpointWrite)
            .filter(
                LangGraphCheckpointWrite.thread_id == thread_id,
                LangGraphCheckpointWrite.checkpoint_ns == checkpoint_ns,
                LangGraphCheckpointWrite.checkpoint_id == checkpoint_id,
            )
            .all()
        )
        rows.sort(key=lambda r: writes_sort_key(r.task_path, r.task_id, r.write_idx))
        return [
            (r.task_id, r.channel, (r.value_type, bytes(r.value_blob)), r.task_path)
            for r in rows
        ]

    def _row_to_tuple(
        self,
        session: Session,
        row: LangGraphCheckpoint,
        *,
        config_override: Optional[RunnableConfig] = None,
    ) -> CheckpointTuple:
        checkpoint_data: Checkpoint = self.serde.loads_typed(
            (row.checkpoint_type, bytes(row.checkpoint_blob))
        )
        metadata: CheckpointMetadata = self.serde.loads_typed(
            (row.metadata_type, bytes(row.metadata_blob))
        )
        writes = self._load_ordered_writes(
            session, row.thread_id, row.checkpoint_ns, row.checkpoint_id
        )
        channel_values = self._load_blobs(
            session, row.thread_id, row.checkpoint_ns, checkpoint_data.get("channel_versions", {})
        )
        resolved_cfg: RunnableConfig = config_override or {
            "configurable": {
                "thread_id": row.thread_id,
                "checkpoint_ns": row.checkpoint_ns,
                "checkpoint_id": row.checkpoint_id,
            }
        }
        parent_cfg: Optional[RunnableConfig] = (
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
        return CheckpointTuple(
            config=resolved_cfg,
            checkpoint={
                **checkpoint_data,
                "channel_values": channel_values,
            },
            metadata=metadata,
            parent_config=parent_cfg,
            pending_writes=[
                (tid, ch, self.serde.loads_typed(val)) for tid, ch, val, _ in writes
            ],
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id: str = config["configurable"]["thread_id"]
        checkpoint_ns: str = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)

        with self._io_lock:
            with self._new_session() as session:
                if checkpoint_id:
                    row = session.get(
                        LangGraphCheckpoint,
                        (thread_id, checkpoint_ns, checkpoint_id),
                    )
                    if row is None:
                        return None
                    return self._row_to_tuple(session, row, config_override=config)

                row = (
                    session.query(LangGraphCheckpoint)
                    .filter(
                        LangGraphCheckpoint.thread_id == thread_id,
                        LangGraphCheckpoint.checkpoint_ns == checkpoint_ns,
                    )
                    .order_by(desc(LangGraphCheckpoint.checkpoint_id))
                    .first()
                )
                if row is None:
                    return None
                return self._row_to_tuple(session, row)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        with self._io_lock:
            with self._new_session() as session:
                q = session.query(LangGraphCheckpoint)
                if config:
                    q = q.filter(
                        LangGraphCheckpoint.thread_id == config["configurable"]["thread_id"]
                    )
                    if config["configurable"].get("checkpoint_ns") is not None:
                        q = q.filter(
                            LangGraphCheckpoint.checkpoint_ns
                            == config["configurable"]["checkpoint_ns"]
                        )
                    cfg_cp_id = get_checkpoint_id(config)
                    if cfg_cp_id:
                        q = q.filter(LangGraphCheckpoint.checkpoint_id == cfg_cp_id)

                if before and (before_cp_id := get_checkpoint_id(before)):
                    q = q.filter(LangGraphCheckpoint.checkpoint_id < before_cp_id)

                q = q.order_by(desc(LangGraphCheckpoint.checkpoint_id))
                rows = q.all()

                emitted = 0
                for row in rows:
                    meta = self.serde.loads_typed((row.metadata_type, bytes(row.metadata_blob)))
                    if filter and not all(
                        query_val == meta.get(query_k)
                        for query_k, query_val in filter.items()
                    ):
                        continue
                    yield self._row_to_tuple(session, row)
                    emitted += 1
                    if limit is not None and emitted >= limit:
                        break

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        c = checkpoint.copy()
        thread_id: str = config["configurable"]["thread_id"]
        checkpoint_ns: str = config["configurable"].get("checkpoint_ns", "")
        values: dict[str, Any] = c.pop("channel_values")  # type: ignore[misc]
        _assert_no_raw_binary_in_state(values)

        cp_type, cp_blob = self.serde.dumps_typed(c)
        meta_type, meta_blob = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        parent_cp_id = config["configurable"].get("checkpoint_id")

        with self._io_lock:
            with self._new_session() as session:
                for channel, version in new_versions.items():
                    ver_str = str(version)
                    if channel in values:
                        val_type, val_blob = self.serde.dumps_typed(values[channel])
                    else:
                        val_type, val_blob = ("empty", b"")

                    existing_blob = session.get(
                        LangGraphCheckpointBlob,
                        (thread_id, checkpoint_ns, channel, ver_str),
                    )
                    if existing_blob is None:
                        session.add(
                            LangGraphCheckpointBlob(
                                thread_id=thread_id,
                                checkpoint_ns=checkpoint_ns,
                                channel=channel,
                                version=ver_str,
                                value_type=val_type,
                                value_blob=val_blob,
                            )
                        )
                    else:
                        existing_blob.value_type = val_type
                        existing_blob.value_blob = val_blob

                existing_cp = session.get(
                    LangGraphCheckpoint,
                    (thread_id, checkpoint_ns, checkpoint["id"]),
                )
                if existing_cp is None:
                    session.add(
                        LangGraphCheckpoint(
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint["id"],
                            parent_checkpoint_id=parent_cp_id,
                            checkpoint_type=cp_type,
                            checkpoint_blob=cp_blob,
                            metadata_type=meta_type,
                            metadata_blob=meta_blob,
                        )
                    )
                else:
                    existing_cp.parent_checkpoint_id = parent_cp_id
                    existing_cp.checkpoint_type = cp_type
                    existing_cp.checkpoint_blob = cp_blob
                    existing_cp.metadata_type = meta_type
                    existing_cp.metadata_blob = meta_blob

                session.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id: str = config["configurable"]["thread_id"]
        checkpoint_ns: str = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id: str = config["configurable"]["checkpoint_id"]

        for channel, val in writes:
            _assert_no_raw_binary_in_state(val, path=f"write.{channel}")

        with self._io_lock:
            with self._new_session() as session:
                for pos, (channel, val) in enumerate(writes):
                    idx = WRITES_IDX_MAP.get(channel, pos)
                    existing = session.get(
                        LangGraphCheckpointWrite,
                        (thread_id, checkpoint_ns, checkpoint_id, task_id, idx),
                    )
                    if idx >= 0 and existing is not None:
                        continue
                    val_type, val_blob = self.serde.dumps_typed(val)
                    if existing is None:
                        session.add(
                            LangGraphCheckpointWrite(
                                thread_id=thread_id,
                                checkpoint_ns=checkpoint_ns,
                                checkpoint_id=checkpoint_id,
                                task_id=task_id,
                                write_idx=idx,
                                channel=channel,
                                task_path=task_path,
                                value_type=val_type,
                                value_blob=val_blob,
                            )
                        )
                    else:
                        existing.channel = channel
                        existing.task_path = task_path
                        existing.value_type = val_type
                        existing.value_blob = val_blob
                session.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._io_lock:
            with self._new_session() as session:
                session.query(LangGraphCheckpointWrite).filter(
                    LangGraphCheckpointWrite.thread_id == thread_id
                ).delete()
                session.query(LangGraphCheckpointBlob).filter(
                    LangGraphCheckpointBlob.thread_id == thread_id
                ).delete()
                session.query(LangGraphCheckpoint).filter(
                    LangGraphCheckpoint.thread_id == thread_id
                ).delete()
                session.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        return self.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        return self.delete_thread(thread_id)

    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"
