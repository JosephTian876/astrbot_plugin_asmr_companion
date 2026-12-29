"""Async-safe SQLite WAL job & SHA-256 segment checkpoint store.

All SQLite and filesystem I/O executes strictly inside synchronous helpers
delegated via asyncio.to_thread() with atomic replace writes, guaranteeing
zero event-loop blocking and crash-safe persistence.

Zero AstrBot imports, zero logging/print calls.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import AsmrJob, AsmrStoryboard, RenderProgress


@dataclass(slots=True)
class SegmentCheckpoint:
    """Cached synthesized segment audio metadata keyed by SHA-256."""

    cache_key: str
    audio_path: str
    sample_rate: int
    duration_sec: float
    provider_id: str
    voice: str
    text_preview: str
    created_at: float
    last_used_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "cache_key": self.cache_key,
            "audio_path": self.audio_path,
            "sample_rate": self.sample_rate,
            "duration_sec": self.duration_sec,
            "provider_id": self.provider_id,
            "voice": self.voice,
            "text_preview": self.text_preview,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
        }


def write_bytes_atomic_sync(path: str | Path, data: bytes) -> str:
    """Atomically write bytes via sibling temp file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(target)


def write_text_atomic_sync(
    path: str | Path,
    text: str,
    encoding: str = "utf-8",
) -> str:
    """Atomically write UTF-8 text via sibling temp file + os.replace."""
    return write_bytes_atomic_sync(path, text.encode(encoding))


def write_json_atomic_sync(path: str | Path, payload: Any) -> str:
    """Atomically write formatted UTF-8 JSON."""
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return write_text_atomic_sync(path, serialized, encoding="utf-8")


class AsmrJobStore:
    """Async-safe SQLite WAL repository for ASMR jobs and segment checkpoints."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._lock = asyncio.Lock()

    def _connect_sync(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema_sync(self) -> None:
        conn = self._connect_sync()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL,
                    preset_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL DEFAULT '',
                    session_umo TEXT NOT NULL DEFAULT '',
                    storyboard_json TEXT NOT NULL,
                    progress_json TEXT NOT NULL,
                    outputs_json TEXT NOT NULL DEFAULT '{}',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_created_at
                    ON jobs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_jobs_status
                    ON jobs(status);
                CREATE INDEX IF NOT EXISTS idx_jobs_owner
                    ON jobs(owner_id);

                CREATE TABLE IF NOT EXISTS segment_checkpoints (
                    cache_key TEXT PRIMARY KEY,
                    audio_path TEXT NOT NULL,
                    sample_rate INTEGER NOT NULL,
                    duration_sec REAL NOT NULL,
                    provider_id TEXT NOT NULL DEFAULT '',
                    voice TEXT NOT NULL DEFAULT '',
                    text_preview TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    last_used_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_checkpoints_last_used
                    ON segment_checkpoints(last_used_at);

                CREATE TABLE IF NOT EXISTS recipes (
                    recipe_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    preset_id TEXT NOT NULL DEFAULT 'custom',
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_recipes_updated_at
                    ON recipes(updated_at DESC);
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _row_to_job(self, row: sqlite3.Row) -> AsmrJob:
        storyboard = AsmrStoryboard.from_dict(
            json.loads(row["storyboard_json"]),
            enforce_pacing=False,
        )
        progress = RenderProgress.from_dict(json.loads(row["progress_json"]))
        return AsmrJob(
            job_id=row["job_id"],
            storyboard=storyboard,
            status=row["status"],
            owner_id=row["owner_id"],
            session_umo=row["session_umo"],
            progress=progress,
            outputs=json.loads(row["outputs_json"] or "{}"),
            metrics=json.loads(row["metrics_json"] or "{}"),
            error=row["error"] or "",
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            completed_at=(
                float(row["completed_at"]) if row["completed_at"] is not None else None
            ),
        )

    def _create_job_sync(self, job: AsmrJob) -> AsmrJob:
        conn = self._connect_sync()
        try:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, status, title, preset_id, owner_id, session_umo,
                    storyboard_json, progress_json, outputs_json, metrics_json,
                    error, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.status,
                    job.storyboard.title,
                    job.storyboard.preset_id,
                    job.owner_id,
                    job.session_umo,
                    json.dumps(job.storyboard.to_dict(), ensure_ascii=False),
                    json.dumps(
                        job.progress.to_dict() if job.progress else {},
                        ensure_ascii=False,
                    ),
                    json.dumps(job.outputs, ensure_ascii=False),
                    json.dumps(job.metrics, ensure_ascii=False),
                    job.error,
                    job.created_at,
                    job.updated_at,
                    job.completed_at,
                ),
            )
            conn.commit()
            return job
        finally:
            conn.close()

    def _get_job_sync(self, job_id: str) -> AsmrJob | None:
        conn = self._connect_sync()
        try:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            return self._row_to_job(row) if row is not None else None
        finally:
            conn.close()

    def _list_jobs_sync(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        owner_id: str | None = None,
    ) -> list[AsmrJob]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if owner_id:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])

        conn = self._connect_sync()
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._row_to_job(r) for r in rows]
        finally:
            conn.close()

    def _count_jobs_sync(
        self,
        status: str | None = None,
        owner_id: str | None = None,
    ) -> int:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if owner_id:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT COUNT(*) FROM jobs {where}"
        conn = self._connect_sync()
        try:
            return int(conn.execute(sql, tuple(params)).fetchone()[0])
        finally:
            conn.close()

    def _update_progress_sync(
        self,
        job_id: str,
        progress: RenderProgress,
        status: str | None = None,
        allow_from_terminal: bool = False,
    ) -> None:
        now = time.time()
        conn = self._connect_sync()
        try:
            if status == "queued" or (allow_from_terminal and status is not None):
                conn.execute(
                    "UPDATE jobs SET status = ?, progress_json = ?, error = '', updated_at = ? WHERE job_id = ?",
                    (
                        status,
                        json.dumps(progress.to_dict(), ensure_ascii=False),
                        now,
                        job_id,
                    ),
                )
            elif status is not None:
                conn.execute(
                    "UPDATE jobs SET status = ?, progress_json = ?, updated_at = ? WHERE job_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                    (
                        status,
                        json.dumps(progress.to_dict(), ensure_ascii=False),
                        now,
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET progress_json = ?, updated_at = ? WHERE job_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                    (
                        json.dumps(progress.to_dict(), ensure_ascii=False),
                        now,
                        job_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def _update_storyboard_sync(
        self,
        job_id: str,
        storyboard: AsmrStoryboard,
        session_umo: str | None = None,
    ) -> None:
        now = time.time()
        conn = self._connect_sync()
        try:
            if session_umo is not None:
                conn.execute(
                    """
                    UPDATE jobs
                       SET title = ?, preset_id = ?, storyboard_json = ?, session_umo = ?, updated_at = ?
                     WHERE job_id = ?
                    """,
                    (
                        storyboard.title,
                        storyboard.preset_id,
                        json.dumps(storyboard.to_dict(), ensure_ascii=False),
                        str(session_umo).strip(),
                        now,
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE jobs
                       SET title = ?, preset_id = ?, storyboard_json = ?, updated_at = ?
                     WHERE job_id = ?
                    """,
                    (
                        storyboard.title,
                        storyboard.preset_id,
                        json.dumps(storyboard.to_dict(), ensure_ascii=False),
                        now,
                        job_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def _update_session_umo_sync(
        self,
        job_id: str,
        session_umo: str,
    ) -> None:
        now = time.time()
        conn = self._connect_sync()
        try:
            conn.execute(
                "UPDATE jobs SET session_umo = ?, updated_at = ? WHERE job_id = ?",
                (str(session_umo or "").strip(), now, job_id),
            )
            conn.commit()
        finally:
            conn.close()

    def _complete_job_sync(
        self,
        job_id: str,
        outputs: dict[str, str],
        metrics: dict[str, Any],
        progress: RenderProgress | None = None,
    ) -> None:
        now = time.time()
        conn = self._connect_sync()
        try:
            if progress is not None:
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = 'completed',
                           outputs_json = ?,
                           metrics_json = ?,
                           progress_json = ?,
                           error = '',
                           updated_at = ?,
                           completed_at = ?
                     WHERE job_id = ? AND status != 'cancelled'
                    """,
                    (
                        json.dumps(outputs, ensure_ascii=False),
                        json.dumps(metrics, ensure_ascii=False),
                        json.dumps(progress.to_dict(), ensure_ascii=False),
                        now,
                        now,
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = 'completed',
                           outputs_json = ?,
                           metrics_json = ?,
                           error = '',
                           updated_at = ?,
                           completed_at = ?
                     WHERE job_id = ? AND status != 'cancelled'
                    """,
                    (
                        json.dumps(outputs, ensure_ascii=False),
                        json.dumps(metrics, ensure_ascii=False),
                        now,
                        now,
                        job_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def _fail_job_sync(self, job_id: str, error: str, status: str = "failed") -> None:
        now = time.time()
        conn = self._connect_sync()
        try:
            if status == "cancelled":
                conn.execute(
                    "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE job_id = ? AND status NOT IN ('completed', 'failed')",
                    (status, str(error), now, job_id),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE job_id = ? AND status != 'cancelled'",
                    (status, str(error), now, job_id),
                )
            conn.commit()
        finally:
            conn.close()

    def _delete_job_sync(
        self,
        job_id: str,
        remove_files: bool = False,
        workspace_dir: str | Path | None = None,
    ) -> bool:
        job = self._get_job_sync(job_id)
        if job is None:
            return False
        if remove_files:
            allowed_root = (
                Path(workspace_dir).resolve(strict=False)
                if workspace_dir is not None
                else self.db_path.parent.resolve(strict=False)
            )
            for out_path in job.outputs.values():
                try:
                    p = Path(out_path).resolve(strict=False)
                    if p.is_relative_to(allowed_root) and p.is_file():
                        p.unlink()
                except (OSError, ValueError):
                    pass
            # Also clean the entire per-job workspace directory (manifest.json, role_cover.png, empty dir)
            if job_id and "/" not in job_id and "\\" not in job_id and ".." not in job_id:
                jobs_root = (allowed_root / "jobs").resolve(strict=False)
                job_dir = (jobs_root / job_id).resolve(strict=False)
                try:
                    if job_dir.is_relative_to(jobs_root) and job_dir != jobs_root and job_dir.is_dir():
                        shutil.rmtree(job_dir, ignore_errors=True)
                except (OSError, ValueError):
                    pass
        conn = self._connect_sync()
        try:
            cur = conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def _get_checkpoint_sync(self, cache_key: str) -> SegmentCheckpoint | None:
        conn = self._connect_sync()
        try:
            row = conn.execute(
                "SELECT * FROM segment_checkpoints WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row is None:
                return None
            audio_path = str(row["audio_path"])
            if not os.path.isfile(audio_path) or os.path.getsize(audio_path) == 0:
                conn.execute(
                    "DELETE FROM segment_checkpoints WHERE cache_key = ?",
                    (cache_key,),
                )
                conn.commit()
                return None
            now = time.time()
            conn.execute(
                "UPDATE segment_checkpoints SET last_used_at = ? WHERE cache_key = ?",
                (now, cache_key),
            )
            conn.commit()
            return SegmentCheckpoint(
                cache_key=row["cache_key"],
                audio_path=audio_path,
                sample_rate=int(row["sample_rate"]),
                duration_sec=float(row["duration_sec"]),
                provider_id=row["provider_id"] or "",
                voice=row["voice"] or "",
                text_preview=row["text_preview"] or "",
                created_at=float(row["created_at"]),
                last_used_at=now,
            )
        finally:
            conn.close()

    def _put_checkpoint_sync(
        self,
        cache_key: str,
        audio_path: str,
        sample_rate: int,
        duration_sec: float,
        provider_id: str = "",
        voice: str = "",
        text_preview: str = "",
    ) -> SegmentCheckpoint:
        now = time.time()
        preview = str(text_preview or "")[:120]
        conn = self._connect_sync()
        try:
            conn.execute(
                """
                INSERT INTO segment_checkpoints (
                    cache_key, audio_path, sample_rate, duration_sec,
                    provider_id, voice, text_preview, created_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    audio_path = excluded.audio_path,
                    sample_rate = excluded.sample_rate,
                    duration_sec = excluded.duration_sec,
                    provider_id = excluded.provider_id,
                    voice = excluded.voice,
                    text_preview = excluded.text_preview,
                    last_used_at = excluded.last_used_at
                """,
                (
                    cache_key,
                    str(audio_path),
                    int(sample_rate),
                    float(duration_sec),
                    provider_id,
                    voice,
                    preview,
                    now,
                    now,
                ),
            )
            conn.commit()
            return SegmentCheckpoint(
                cache_key=cache_key,
                audio_path=str(audio_path),
                sample_rate=int(sample_rate),
                duration_sec=float(duration_sec),
                provider_id=provider_id,
                voice=voice,
                text_preview=preview,
                created_at=now,
                last_used_at=now,
            )
        finally:
            conn.close()

    def _prune_checkpoints_sync(self, retention_days: int) -> int:
        cutoff = time.time() - max(1, int(retention_days)) * 86400.0
        conn = self._connect_sync()
        try:
            rows = conn.execute(
                "SELECT cache_key, audio_path FROM segment_checkpoints WHERE last_used_at < ?",
                (cutoff,),
            ).fetchall()
            removed = 0
            for row in rows:
                p = Path(row["audio_path"])
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
                conn.execute(
                    "DELETE FROM segment_checkpoints WHERE cache_key = ?",
                    (row["cache_key"],),
                )
                removed += 1
            conn.commit()
            return removed
        finally:
            conn.close()

    def _stats_sync(self) -> dict[str, Any]:
        conn = self._connect_sync()
        try:
            total_jobs = int(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
            completed_jobs = int(
                conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'completed'").fetchone()[0]
            )
            checkpoints = int(
                conn.execute("SELECT COUNT(*) FROM segment_checkpoints").fetchone()[0]
            )
            journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])
            return {
                "total_jobs": total_jobs,
                "completed_jobs": completed_jobs,
                "cached_segments": checkpoints,
                "journal_mode": journal_mode,
            }
        finally:
            conn.close()

    def _row_to_recipe(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = json.loads(row["payload_json"] or "{}")
        return {
            "recipe_id": row["recipe_id"],
            "name": row["name"],
            "description": row["description"] or "",
            "preset_id": row["preset_id"] or "custom",
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _list_recipes_sync(self) -> list[dict[str, Any]]:
        conn = self._connect_sync()
        try:
            rows = conn.execute(
                "SELECT * FROM recipes ORDER BY updated_at DESC"
            ).fetchall()
            return [self._row_to_recipe(r) for r in rows]
        finally:
            conn.close()

    def _get_recipe_sync(self, recipe_id: str) -> dict[str, Any] | None:
        conn = self._connect_sync()
        try:
            row = conn.execute(
                "SELECT * FROM recipes WHERE recipe_id = ?",
                (recipe_id,),
            ).fetchone()
            return self._row_to_recipe(row) if row is not None else None
        finally:
            conn.close()

    def _save_recipe_sync(
        self,
        *,
        recipe_id: str = "",
        name: str,
        description: str = "",
        preset_id: str = "custom",
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("配方名称不能为空")
        rid = str(recipe_id or "").strip() or f"recipe_{uuid.uuid4().hex[:10]}"
        if "/" in rid or "\\" in rid or ".." in rid:
            raise ValueError(f"非法配方 ID: {rid!r}")
        now = time.time()
        serialized = json.dumps(payload if isinstance(payload, dict) else {}, ensure_ascii=False)
        conn = self._connect_sync()
        try:
            existing = conn.execute(
                "SELECT created_at FROM recipes WHERE recipe_id = ?", (rid,)
            ).fetchone()
            created_at = float(existing["created_at"]) if existing is not None else now
            conn.execute(
                """
                INSERT INTO recipes (
                    recipe_id, name, description, preset_id, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(recipe_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    preset_id = excluded.preset_id,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    rid,
                    clean_name[:120],
                    str(description or "").strip()[:500],
                    str(preset_id or "custom").strip()[:64],
                    serialized,
                    created_at,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM recipes WHERE recipe_id = ?", (rid,)
            ).fetchone()
            assert row is not None
            return self._row_to_recipe(row)
        finally:
            conn.close()

    def _delete_recipe_sync(self, recipe_id: str) -> bool:
        conn = self._connect_sync()
        try:
            cur = conn.execute("DELETE FROM recipes WHERE recipe_id = ?", (recipe_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    async def initialize(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._init_schema_sync)

    async def create_job(self, job: AsmrJob) -> AsmrJob:
        async with self._lock:
            return await asyncio.to_thread(self._create_job_sync, job)

    async def get_job(self, job_id: str) -> AsmrJob | None:
        async with self._lock:
            return await asyncio.to_thread(self._get_job_sync, job_id)

    async def list_jobs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        owner_id: str | None = None,
    ) -> list[AsmrJob]:
        async with self._lock:
            return await asyncio.to_thread(
                self._list_jobs_sync, limit, offset, status, owner_id
            )

    async def count_jobs(
        self,
        *,
        status: str | None = None,
        owner_id: str | None = None,
    ) -> int:
        async with self._lock:
            return await asyncio.to_thread(self._count_jobs_sync, status, owner_id)

    async def update_job_progress(
        self,
        job_id: str,
        progress: RenderProgress,
        *,
        status: str | None = None,
        allow_from_terminal: bool = False,
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._update_progress_sync,
                job_id,
                progress,
                status,
                allow_from_terminal,
            )

    async def update_job_storyboard(
        self,
        job_id: str,
        storyboard: AsmrStoryboard,
        *,
        session_umo: str | None = None,
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._update_storyboard_sync, job_id, storyboard, session_umo
            )

    async def update_job_session_umo(
        self,
        job_id: str,
        session_umo: str,
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(self._update_session_umo_sync, job_id, session_umo)

    async def complete_job(
        self,
        job_id: str,
        outputs: dict[str, str],
        metrics: dict[str, Any],
        *,
        progress: RenderProgress | None = None,
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._complete_job_sync, job_id, outputs, metrics, progress
            )

    async def fail_job(self, job_id: str, error: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._fail_job_sync, job_id, error, "failed")

    async def cancel_job(self, job_id: str, reason: str = "已取消") -> None:
        async with self._lock:
            await asyncio.to_thread(self._fail_job_sync, job_id, reason, "cancelled")

    async def delete_job(
        self,
        job_id: str,
        *,
        remove_files: bool = False,
        workspace_dir: str | Path | None = None,
    ) -> bool:
        async with self._lock:
            return await asyncio.to_thread(
                self._delete_job_sync, job_id, remove_files, workspace_dir
            )

    async def get_segment_checkpoint(self, cache_key: str) -> SegmentCheckpoint | None:
        async with self._lock:
            return await asyncio.to_thread(self._get_checkpoint_sync, cache_key)

    async def put_segment_checkpoint(
        self,
        cache_key: str,
        audio_path: str,
        sample_rate: int,
        duration_sec: float,
        *,
        provider_id: str = "",
        voice: str = "",
        text_preview: str = "",
    ) -> SegmentCheckpoint:
        async with self._lock:
            return await asyncio.to_thread(
                self._put_checkpoint_sync,
                cache_key,
                audio_path,
                sample_rate,
                duration_sec,
                provider_id,
                voice,
                text_preview,
            )

    async def prune_expired_checkpoints(self, retention_days: int) -> int:
        async with self._lock:
            return await asyncio.to_thread(self._prune_checkpoints_sync, retention_days)

    async def get_stats(self) -> dict[str, Any]:
        async with self._lock:
            return await asyncio.to_thread(self._stats_sync)

    async def list_recipes(self) -> list[dict[str, Any]]:
        async with self._lock:
            return await asyncio.to_thread(self._list_recipes_sync)

    async def get_recipe(self, recipe_id: str) -> dict[str, Any] | None:
        async with self._lock:
            return await asyncio.to_thread(self._get_recipe_sync, recipe_id)

    async def save_recipe(
        self,
        *,
        name: str,
        payload: dict[str, Any],
        recipe_id: str = "",
        description: str = "",
        preset_id: str = "custom",
    ) -> dict[str, Any]:
        async with self._lock:
            return await asyncio.to_thread(
                self._save_recipe_sync,
                recipe_id=recipe_id,
                name=name,
                description=description,
                preset_id=preset_id,
                payload=payload,
            )

    async def delete_recipe(self, recipe_id: str) -> bool:
        async with self._lock:
            return await asyncio.to_thread(self._delete_recipe_sync, recipe_id)


def cleanup_directory_sync(path: str | Path) -> None:
    p = Path(path)
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)


__all__ = [
    "AsmrJobStore",
    "SegmentCheckpoint",
    "cleanup_directory_sync",
    "write_bytes_atomic_sync",
    "write_json_atomic_sync",
    "write_text_atomic_sync",
]
