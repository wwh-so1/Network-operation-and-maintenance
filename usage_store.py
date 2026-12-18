# -*- coding: utf-8 -*-
"""服务端持久化的调用额度、登录锁定和反馈存储。"""

from __future__ import annotations

import os
import json
import hashlib
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_DIR / ".state" / "console.sqlite3"
MODEL_WINDOW_SECONDS = 3_600
LOGIN_FAILURE_WINDOW_SECONDS = 300


class UsageStoreError(RuntimeError):
    """服务端状态数据库不可用。"""


@dataclass(frozen=True)
class UsageReservation:
    allowed: bool
    reason: str
    used: int
    remaining: int
    retry_after: int = 0
    event_id: int | None = None


class UsageStore:
    """使用 SQLite 原子事务跨会话保存限额与登录状态。"""

    def __init__(self, path: Path | str | None = None) -> None:
        configured = os.environ.get("CONSOLE_STATE_DB", "").strip()
        self.path = Path(path or configured or DEFAULT_DB_PATH)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as connection:
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS model_usage (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        principal TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        model TEXT NOT NULL DEFAULT '',
                        duration_ms REAL,
                        attempts INTEGER,
                        success INTEGER,
                        prompt_tokens INTEGER,
                        completion_tokens INTEGER,
                        finished_at REAL
                    );
                    CREATE INDEX IF NOT EXISTS idx_model_usage_principal_time
                        ON model_usage(principal, created_at);
                    CREATE TABLE IF NOT EXISTS login_state (
                        policy_key TEXT PRIMARY KEY,
                        failures INTEGER NOT NULL DEFAULT 0,
                        last_failure_at REAL NOT NULL DEFAULT 0,
                        locked_until REAL NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS feedback (
                        message_id TEXT PRIMARY KEY,
                        principal TEXT NOT NULL,
                        helpful INTEGER NOT NULL,
                        references_json TEXT NOT NULL,
                        model TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_versions (
                        digest TEXT PRIMARY KEY,
                        filename TEXT NOT NULL,
                        note TEXT NOT NULL,
                        content BLOB NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        case_count INTEGER NOT NULL,
                        category_count INTEGER NOT NULL,
                        principal TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        is_published INTEGER NOT NULL DEFAULT 0,
                        published_at REAL,
                        published_by TEXT NOT NULL DEFAULT '',
                        review_status TEXT NOT NULL DEFAULT 'draft',
                        submitted_at REAL,
                        submitted_by TEXT NOT NULL DEFAULT '',
                        reviewed_at REAL,
                        reviewed_by TEXT NOT NULL DEFAULT '',
                        review_note TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS audit_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        principal TEXT NOT NULL,
                        action TEXT NOT NULL,
                        details_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS evaluation_samples (
                        message_id TEXT PRIMARY KEY,
                        principal TEXT NOT NULL,
                        query TEXT NOT NULL,
                        answer TEXT NOT NULL,
                        references_json TEXT NOT NULL,
                        model TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    """
                )
                version_columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(knowledge_versions)"
                    ).fetchall()
                }
                if "is_published" not in version_columns:
                    connection.execute(
                        "ALTER TABLE knowledge_versions ADD COLUMN is_published INTEGER NOT NULL DEFAULT 0"
                    )
                if "published_at" not in version_columns:
                    connection.execute(
                        "ALTER TABLE knowledge_versions ADD COLUMN published_at REAL"
                    )
                if "published_by" not in version_columns:
                    connection.execute(
                        "ALTER TABLE knowledge_versions ADD COLUMN published_by TEXT NOT NULL DEFAULT ''"
                    )
                usage_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(model_usage)")
                }
                for column, definition in (
                    ("model", "TEXT NOT NULL DEFAULT ''"),
                    ("duration_ms", "REAL"),
                    ("attempts", "INTEGER"),
                    ("success", "INTEGER"),
                    ("prompt_tokens", "INTEGER"),
                    ("completion_tokens", "INTEGER"),
                    ("finished_at", "REAL"),
                ):
                    if column not in usage_columns:
                        connection.execute(
                            f"ALTER TABLE model_usage ADD COLUMN {column} {definition}"
                        )
                review_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(knowledge_versions)")
                }
                for column, definition in (
                    ("review_status", "TEXT NOT NULL DEFAULT 'draft'"),
                    ("submitted_at", "REAL"),
                    ("submitted_by", "TEXT NOT NULL DEFAULT ''"),
                    ("reviewed_at", "REAL"),
                    ("reviewed_by", "TEXT NOT NULL DEFAULT ''"),
                    ("review_note", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if column not in review_columns:
                        connection.execute(
                            f"ALTER TABLE knowledge_versions ADD COLUMN {column} {definition}"
                        )
                connection.execute(
                    "UPDATE knowledge_versions SET review_status = 'published' WHERE is_published = 1"
                )
        except (OSError, sqlite3.Error) as exc:
            raise UsageStoreError(f"无法初始化服务端状态数据库：{exc}") from exc

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=5,
            isolation_level=None,
        )
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def usage_snapshot(
        self,
        principal: str,
        limit: int,
        *,
        cooldown_seconds: int = 0,
        now: float | None = None,
    ) -> dict[str, int]:
        """读取当前用量；不产生调用记录。"""
        current = time.time() if now is None else now
        cutoff = current - MODEL_WINDOW_SECONDS
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT kind, created_at FROM model_usage
                    WHERE principal = ? AND created_at > ?
                    ORDER BY created_at
                    """,
                    (principal, cutoff),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取调用额度：{exc}") from exc
        used = len(rows)
        remaining = -1 if limit <= 0 else max(0, limit - used)
        quota_retry = 0
        if limit > 0 and used >= limit and rows:
            quota_retry = max(1, int(rows[0][1] + MODEL_WINDOW_SECONDS - current + 0.999))
        test_times = [stamp for kind, stamp in rows if kind == "test"]
        test_retry = 0
        if cooldown_seconds > 0 and test_times:
            test_retry = max(
                0,
                int(test_times[-1] + cooldown_seconds - current + 0.999),
            )
        return {
            "used": used,
            "remaining": remaining,
            "quota_retry_after": quota_retry,
            "test_retry_after": test_retry,
        }

    def reserve_model_call(
        self,
        principal: str,
        limit: int,
        kind: str,
        *,
        cooldown_seconds: int = 0,
        now: float | None = None,
    ) -> UsageReservation:
        """在调用供应商前原子检查并预占一次逻辑调用。"""
        current = time.time() if now is None else now
        cutoff = current - MODEL_WINDOW_SECONDS
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM model_usage WHERE principal = ? AND created_at <= ?",
                (principal, cutoff),
            )
            rows = connection.execute(
                """
                SELECT kind, created_at FROM model_usage
                WHERE principal = ? ORDER BY created_at
                """,
                (principal,),
            ).fetchall()
            if kind == "test" and cooldown_seconds > 0:
                test_times = [stamp for event_kind, stamp in rows if event_kind == "test"]
                if test_times and current - test_times[-1] < cooldown_seconds:
                    retry_after = max(
                        1,
                        int(test_times[-1] + cooldown_seconds - current + 0.999),
                    )
                    connection.execute("ROLLBACK")
                    return UsageReservation(
                        False,
                        "test_cooldown",
                        len(rows),
                        max(0, limit - len(rows)) if limit > 0 else -1,
                        retry_after,
                    )
            if limit > 0 and len(rows) >= limit:
                retry_after = max(
                    1,
                    int(rows[0][1] + MODEL_WINDOW_SECONDS - current + 0.999),
                )
                connection.execute("ROLLBACK")
                return UsageReservation(
                    False,
                    "quota_exhausted",
                    len(rows),
                    0,
                    retry_after,
                )
            cursor = connection.execute(
                "INSERT INTO model_usage(principal, kind, created_at) VALUES (?, ?, ?)",
                (principal, kind, current),
            )
            connection.execute("COMMIT")
            used = len(rows) + 1
            return UsageReservation(
                True,
                "",
                used,
                max(0, limit - used) if limit > 0 else -1,
                0,
                int(cursor.lastrowid),
            )
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法记录调用额度：{exc}") from exc
        finally:
            connection.close()

    def login_retry_after(self, policy_key: str, *, now: float | None = None) -> int:
        current = time.time() if now is None else now
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT locked_until FROM login_state WHERE policy_key = ?",
                    (policy_key,),
                ).fetchone()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取登录状态：{exc}") from exc
        if not row:
            return 0
        return max(0, int(float(row[0]) - current + 0.999))

    def finish_model_call(
        self,
        event_id: int | None,
        *,
        model: str,
        duration_ms: float,
        attempts: int,
        success: bool,
        usage: Mapping[str, int] | None = None,
        now: float | None = None,
    ) -> None:
        """补充逻辑调用的耗时、尝试次数和可用令牌统计，不保存正文。"""
        if event_id is None:
            return
        completed_at = time.time() if now is None else now
        values = usage or {}
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    UPDATE model_usage SET
                        model = ?, duration_ms = ?, attempts = ?, success = ?,
                        prompt_tokens = ?, completion_tokens = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    (
                        model[:200],
                        max(0.0, float(duration_ms)),
                        max(1, int(attempts)),
                        int(success),
                        values.get("prompt_tokens"),
                        values.get("completion_tokens"),
                        completed_at,
                        event_id,
                    ),
                )
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法记录模型调用指标：{exc}") from exc

    def model_call_metrics(self, days: int = 30, *, now: float | None = None) -> list[dict[str, object]]:
        current = time.time() if now is None else now
        cutoff = current - max(1, int(days)) * 86_400
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT COALESCE(NULLIF(model, ''), '未知模型'),
                           COUNT(*),
                           COALESCE(SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END), 0),
                           AVG(duration_ms), AVG(attempts),
                           COALESCE(SUM(prompt_tokens), 0),
                           COALESCE(SUM(completion_tokens), 0)
                    FROM model_usage
                    WHERE created_at >= ? AND kind = 'chat' AND success IS NOT NULL
                    GROUP BY COALESCE(NULLIF(model, ''), '未知模型')
                    ORDER BY COUNT(*) DESC
                    """,
                    (cutoff,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取模型调用指标：{exc}") from exc
        return [
            {
                "model": row[0],
                "calls": int(row[1]),
                "success": int(row[2]),
                "avg_duration_ms": float(row[3] or 0),
                "avg_attempts": float(row[4] or 0),
                "prompt_tokens": int(row[5]),
                "completion_tokens": int(row[6]),
            }
            for row in rows
        ]

    def record_login_failure(
        self,
        policy_key: str,
        *,
        max_failures: int = 5,
        lock_seconds: int = 60,
        now: float | None = None,
    ) -> tuple[int, int]:
        """记录失败；达到阈值时返回剩余失败次数和锁定秒数。"""
        current = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT failures, last_failure_at, locked_until
                FROM login_state WHERE policy_key = ?
                """,
                (policy_key,),
            ).fetchone()
            failures = int(row[0]) if row else 0
            last_failure = float(row[1]) if row else 0.0
            locked_until = float(row[2]) if row else 0.0
            if locked_until > current:
                connection.execute("COMMIT")
                return 0, max(1, int(locked_until - current + 0.999))
            if current - last_failure > LOGIN_FAILURE_WINDOW_SECONDS:
                failures = 0
            failures += 1
            if failures >= max_failures:
                failures = 0
                locked_until = current + lock_seconds
                retry_after = lock_seconds
            else:
                locked_until = 0.0
                retry_after = 0
            connection.execute(
                """
                INSERT INTO login_state(policy_key, failures, last_failure_at, locked_until)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(policy_key) DO UPDATE SET
                    failures = excluded.failures,
                    last_failure_at = excluded.last_failure_at,
                    locked_until = excluded.locked_until
                """,
                (policy_key, failures, current, locked_until),
            )
            connection.execute("COMMIT")
            remaining = 0 if retry_after else max(0, max_failures - failures)
            return remaining, retry_after
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法记录登录失败：{exc}") from exc
        finally:
            connection.close()

    def clear_login_failures(self, policy_key: str) -> None:
        try:
            with self._connection() as connection:
                connection.execute(
                    "DELETE FROM login_state WHERE policy_key = ?",
                    (policy_key,),
                )
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法清除登录状态：{exc}") from exc

    def save_feedback(
        self,
        message_id: str,
        principal: str,
        helpful: bool,
        references: list[str],
        model: str,
        *,
        now: float | None = None,
    ) -> None:
        """只保存评价、引用编号与模型名，不保存问题和回答正文。"""
        created_at = time.time() if now is None else now
        connection = None
        try:
            connection = self._connect()
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO feedback(
                    message_id, principal, helpful, references_json, model, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    principal = excluded.principal,
                    helpful = excluded.helpful,
                    references_json = excluded.references_json,
                    model = excluded.model,
                    created_at = excluded.created_at
                """,
                (
                    message_id[:100],
                    principal[:100],
                    int(helpful),
                    json.dumps(references[:20], ensure_ascii=False),
                    model[:200],
                    created_at,
                ),
            )
            connection.execute("COMMIT")
        except sqlite3.Error as exc:
            if connection is not None:
                connection.rollback()
            raise UsageStoreError(f"无法保存回答反馈：{exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def feedback_summary(self) -> dict[str, int]:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT COUNT(*), COALESCE(SUM(CASE WHEN helpful = 1 THEN 1 ELSE 0 END), 0)
                    FROM feedback
                    """
                ).fetchone()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取回答反馈：{exc}") from exc
        return {"total": int(row[0]), "helpful": int(row[1])}

    def feedback_records(self, limit: int = 500) -> list[dict[str, object]]:
        """返回不含问答正文的反馈明细，供管理员评估与导出。"""
        safe_limit = max(1, min(int(limit), 5_000))
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT message_id, principal, helpful, references_json, model, created_at
                    FROM feedback ORDER BY created_at DESC LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取回答反馈：{exc}") from exc
        records: list[dict[str, object]] = []
        for row in rows:
            try:
                references = json.loads(row[3])
            except (TypeError, json.JSONDecodeError):
                references = []
            if not isinstance(references, list):
                references = []
            records.append(
                {
                    "message_id": row[0],
                    "principal": row[1],
                    "helpful": bool(row[2]),
                    "references": references,
                    "model": row[4],
                    "created_at": row[5],
                }
            )
        return records

    def save_knowledge_version(
        self,
        content: bytes,
        filename: str,
        principal: str,
        case_count: int,
        category_count: int,
        note: str = "",
        *,
        now: float | None = None,
    ) -> dict[str, object]:
        """显式保存一份知识库快照；相同正文按摘要去重。"""
        digest = hashlib.sha256(content).hexdigest()
        created_at = time.time() if now is None else now
        connection = None
        try:
            connection = self._connect()
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT 1 FROM knowledge_versions WHERE digest = ?",
                (digest,),
            ).fetchone()
            if existing:
                connection.execute(
                    """
                    UPDATE knowledge_versions
                    SET filename = ?, note = ?, principal = ?
                    WHERE digest = ?
                    """,
                    (
                        Path(filename).name[:200],
                        note.strip()[:500],
                        principal[:100],
                        digest,
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO knowledge_versions(
                        digest, filename, note, content, size_bytes,
                        case_count, category_count, principal, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        digest,
                        Path(filename).name[:200],
                        note.strip()[:500],
                        sqlite3.Binary(content),
                        len(content),
                        int(case_count),
                        int(category_count),
                        principal[:100],
                        created_at,
                    ),
                )
            connection.execute("COMMIT")
            return {"digest": digest, "created": existing is None}
        except sqlite3.Error as exc:
            if connection is not None:
                connection.rollback()
            raise UsageStoreError(f"无法保存知识库版本：{exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def list_knowledge_versions(self, limit: int = 30) -> list[dict[str, object]]:
        safe_limit = max(1, min(int(limit), 200))
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT digest, filename, note, size_bytes, case_count,
                           category_count, principal, created_at,
                           is_published, published_at, published_by, review_status,
                           submitted_at, submitted_by, reviewed_at, reviewed_by, review_note
                    FROM knowledge_versions
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取知识库版本：{exc}") from exc
        return [
            {
                "digest": row[0],
                "filename": row[1],
                "note": row[2],
                "size_bytes": row[3],
                "case_count": row[4],
                "category_count": row[5],
                "principal": row[6],
                "created_at": row[7],
                "is_published": bool(row[8]),
                "published_at": row[9],
                "published_by": row[10],
                "review_status": row[11],
                "submitted_at": row[12],
                "submitted_by": row[13],
                "reviewed_at": row[14],
                "reviewed_by": row[15],
                "review_note": row[16],
            }
            for row in rows
        ]

    def load_knowledge_version(self, digest: str) -> dict[str, object] | None:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT digest, filename, note, content, size_bytes,
                           case_count, category_count, principal, created_at,
                           is_published, published_at, published_by, review_status,
                           submitted_at, submitted_by, reviewed_at, reviewed_by, review_note
                    FROM knowledge_versions WHERE digest = ?
                    """,
                    (digest,),
                ).fetchone()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取知识库版本：{exc}") from exc
        if not row:
            return None
        content = bytes(row[3])
        if hashlib.sha256(content).hexdigest() != str(row[0]):
            raise UsageStoreError("知识库版本内容与摘要不一致，已拒绝载入。")
        return {
            "digest": row[0],
            "filename": row[1],
            "note": row[2],
            "content": content,
            "size_bytes": row[4],
            "case_count": row[5],
            "category_count": row[6],
            "principal": row[7],
            "created_at": row[8],
            "is_published": bool(row[9]),
            "published_at": row[10],
            "published_by": row[11],
            "review_status": row[12],
            "submitted_at": row[13],
            "submitted_by": row[14],
            "reviewed_at": row[15],
            "reviewed_by": row[16],
            "review_note": row[17],
        }

    def publish_knowledge_version(
        self,
        digest: str,
        principal: str,
        *,
        now: float | None = None,
    ) -> bool:
        """把指定版本设为唯一的服务端默认版本。"""
        published_at = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM knowledge_versions WHERE digest = ?",
                (digest,),
            ).fetchone()
            if not exists:
                connection.execute("ROLLBACK")
                return False
            connection.execute(
                "UPDATE knowledge_versions SET is_published = 0, published_at = NULL, published_by = '' WHERE is_published = 1"
            )
            connection.execute(
                """
                UPDATE knowledge_versions
                SET is_published = 1, published_at = ?, published_by = ?,
                    review_status = 'published', reviewed_at = ?, reviewed_by = ?
                WHERE digest = ?
                """,
                (published_at, principal[:100], published_at, principal[:100], digest),
            )
            connection.execute("COMMIT")
            return True
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法发布知识库版本：{exc}") from exc
        finally:
            connection.close()

    def unpublish_knowledge_version(self) -> None:
        try:
            with self._connection() as connection:
                connection.execute(
                    "UPDATE knowledge_versions SET is_published = 0, published_at = NULL, published_by = '', review_status = 'draft' WHERE is_published = 1"
                )
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法取消知识库版本发布：{exc}") from exc

    def submit_knowledge_version(
        self, digest: str, principal: str, note: str = "", *, now: float | None = None
    ) -> bool:
        submitted_at = time.time() if now is None else now
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    UPDATE knowledge_versions
                    SET review_status = 'review', submitted_at = ?, submitted_by = ?, review_note = ?
                    WHERE digest = ? AND is_published = 0 AND review_status IN ('draft', 'rejected')
                    """,
                    (submitted_at, principal[:100], note.strip()[:500], digest),
                )
                return cursor.rowcount > 0
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法提交知识库审核：{exc}") from exc

    def review_knowledge_version(
        self, digest: str, principal: str, approved: bool, note: str = "", *, now: float | None = None
    ) -> bool:
        reviewed_at = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM knowledge_versions WHERE digest = ? AND review_status = 'review'",
                (digest,),
            ).fetchone()
            if not exists:
                connection.execute("ROLLBACK")
                return False
            if approved:
                connection.execute(
                    "UPDATE knowledge_versions SET is_published = 0, published_at = NULL, published_by = '' WHERE is_published = 1"
                )
                connection.execute(
                    """
                    UPDATE knowledge_versions SET is_published = 1, published_at = ?, published_by = ?,
                        review_status = 'published', reviewed_at = ?, reviewed_by = ?, review_note = ?
                    WHERE digest = ?
                    """,
                    (reviewed_at, principal[:100], reviewed_at, principal[:100], note.strip()[:500], digest),
                )
            else:
                connection.execute(
                    """
                    UPDATE knowledge_versions SET review_status = 'rejected', reviewed_at = ?, reviewed_by = ?, review_note = ?
                    WHERE digest = ?
                    """,
                    (reviewed_at, principal[:100], note.strip()[:500], digest),
                )
            connection.execute("COMMIT")
            return True
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法审核知识库版本：{exc}") from exc
        finally:
            connection.close()

    def published_knowledge_version(self) -> dict[str, object] | None:
        metadata = self.published_knowledge_version_metadata()
        if not metadata:
            return None
        return self.load_knowledge_version(str(metadata["digest"]))

    def published_knowledge_version_metadata(self) -> dict[str, object] | None:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT digest, filename, size_bytes, case_count,
                           category_count, published_at, published_by
                    FROM knowledge_versions WHERE is_published = 1 LIMIT 1
                    """
                ).fetchone()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取已发布知识库版本：{exc}") from exc
        if not row:
            return None
        return {
            "digest": row[0],
            "filename": row[1],
            "size_bytes": row[2],
            "case_count": row[3],
            "category_count": row[4],
            "published_at": row[5],
            "published_by": row[6],
        }

    def record_audit(
        self,
        principal: str,
        action: str,
        details: dict[str, object] | None = None,
        *,
        now: float | None = None,
    ) -> None:
        created_at = time.time() if now is None else now
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO audit_events(principal, action, details_json, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        principal[:100],
                        action[:100],
                        json.dumps(details or {}, ensure_ascii=False)[:4_000],
                        created_at,
                    ),
                )
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法记录操作审计：{exc}") from exc

    def audit_records(self, limit: int = 100) -> list[dict[str, object]]:
        safe_limit = max(1, min(int(limit), 1_000))
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT principal, action, details_json, created_at
                    FROM audit_events ORDER BY created_at DESC LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取操作审计：{exc}") from exc
        records: list[dict[str, object]] = []
        for row in rows:
            try:
                details = json.loads(row[2])
            except (TypeError, json.JSONDecodeError):
                details = {}
            records.append(
                {
                    "principal": row[0],
                    "action": row[1],
                    "details": details if isinstance(details, dict) else {},
                    "created_at": row[3],
                }
            )
        return records

    def backup_database(self) -> bytes:
        """生成包含 WAL 中已提交内容的一致性 SQLite 快照。"""
        descriptor, temp_name = tempfile.mkstemp(suffix=".sqlite3")
        os.close(descriptor)
        temp_path = Path(temp_name)
        source = None
        destination = None
        try:
            source = self._connect()
            destination = sqlite3.connect(temp_path)
            source.backup(destination)
            destination.commit()
            return temp_path.read_bytes()
        except (OSError, sqlite3.Error) as exc:
            raise UsageStoreError(f"无法生成状态数据库备份：{exc}") from exc
        finally:
            if destination is not None:
                destination.close()
            if source is not None:
                source.close()
            temp_path.unlink(missing_ok=True)

    def prune_inactive_data(
        self,
        *,
        audit_days: int = 365,
        feedback_days: int = 365,
        keep_unpublished_versions: int = 50,
        now: float | None = None,
    ) -> dict[str, int]:
        """清理过期运行数据和多余未发布快照，已发布版本永不自动删除。"""
        current = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            usage = connection.execute(
                "DELETE FROM model_usage WHERE created_at < ?",
                (current - 7_200,),
            ).rowcount
            audit = connection.execute(
                "DELETE FROM audit_events WHERE created_at < ?",
                (current - max(1, int(audit_days)) * 86_400,),
            ).rowcount
            feedback = connection.execute(
                "DELETE FROM feedback WHERE created_at < ?",
                (current - max(1, int(feedback_days)) * 86_400,),
            ).rowcount
            keep = max(1, min(int(keep_unpublished_versions), 500))
            versions = connection.execute(
                """
                DELETE FROM knowledge_versions
                WHERE is_published = 0
                  AND digest NOT IN (
                      SELECT digest FROM knowledge_versions
                      WHERE is_published = 0
                      ORDER BY created_at DESC LIMIT ?
                  )
                """,
                (keep,),
            ).rowcount
            connection.execute("COMMIT")
            return {
                "model_usage": max(0, usage),
                "audit_events": max(0, audit),
                "feedback": max(0, feedback),
                "knowledge_versions": max(0, versions),
            }
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法清理状态数据库：{exc}") from exc
        finally:
            connection.close()

    def state_stats(self) -> dict[str, int]:
        try:
            with self._connection() as connection:
                versions, version_bytes = connection.execute(
                    "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM knowledge_versions"
                ).fetchone()
                feedback = connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
                audit = connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
                usage = connection.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0]
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取状态数据库统计：{exc}") from exc
        return {
            "knowledge_versions": int(versions),
            "knowledge_version_bytes": int(version_bytes),
            "feedback": int(feedback),
            "audit_events": int(audit),
            "model_usage": int(usage),
        }

    def save_evaluation_sample(
        self, message_id: str, principal: str, query: str, answer: str,
        references: list[str], model: str, *, now: float | None = None
    ) -> None:
        """仅由用户主动确认后保存脱敏评测样本。"""
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO evaluation_samples(
                        message_id, principal, query, answer, references_json, model, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(message_id) DO UPDATE SET
                        query = excluded.query, answer = excluded.answer,
                        references_json = excluded.references_json, model = excluded.model
                    """,
                    (message_id, principal[:100], query[:4_000], answer[:20_000],
                     json.dumps(references[:20], ensure_ascii=False), model[:200],
                     time.time() if now is None else now),
                )
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法保存评测样本：{exc}") from exc

    def evaluation_samples(self, limit: int = 500) -> list[dict[str, object]]:
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    "SELECT message_id, query, answer, references_json, model, created_at "
                    "FROM evaluation_samples ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(limit, 5_000)),),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取评测样本：{exc}") from exc
        return [
            {"message_id": r[0], "query": r[1], "answer": r[2],
             "references": json.loads(r[3]), "model": r[4], "created_at": r[5]}
            for r in rows
        ]
