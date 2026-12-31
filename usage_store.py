# -*- coding: utf-8 -*-
"""服务端持久化的调用额度、登录锁定和反馈存储。"""

from __future__ import annotations

import os
import json
import hashlib
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from statistics_standards import rolling_window_cutoff
from usage_maintenance import UsageMaintenanceMixin
from usage_store_constants import (
    API_MINUTE_WINDOW_SECONDS,
    LOGIN_FAILURE_WINDOW_SECONDS,
    MODEL_DAILY_WINDOW_SECONDS,
    MODEL_WINDOW_SECONDS,
)

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_DIR / ".state" / "console.sqlite3"
DEFAULT_API_REQUESTS_PER_MINUTE = 60
DEFAULT_API_REQUESTS_PER_HOUR = 1_000
DEFAULT_API_MAX_CONCURRENCY = 2
SCHEMA_VERSION = 4

_schema_lock = threading.RLock()
_initialized_databases: dict[str, tuple[int, int] | None] = {}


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


@dataclass(frozen=True)
class ApiReservation:
    """一次独立 API 请求的限流与并发预占结果。"""

    allowed: bool
    reason: str
    retry_after: int = 0
    minute_limit: int = 0
    minute_used: int = 0
    minute_remaining: int = -1
    hour_limit: int = 0
    hour_used: int = 0
    hour_remaining: int = -1
    concurrency_limit: int = 0
    concurrency_used: int = 0
    concurrency_remaining: int = -1
    event_id: int | None = None


class UsageStore(UsageMaintenanceMixin):
    """使用 SQLite 原子事务跨会话保存限额与登录状态。"""

    def __init__(self, path: Path | str | None = None) -> None:
        configured = os.environ.get("CONSOLE_STATE_DB", "").strip()
        self.path = Path(path or configured or DEFAULT_DB_PATH)
        cache_key = str(self.path.resolve())
        identity = self._file_identity()
        if (
            identity is not None
            and _initialized_databases.get(cache_key) == identity
        ):
            return
        with _schema_lock:
            identity = self._file_identity()
            if (
                identity is not None
                and _initialized_databases.get(cache_key) == identity
            ):
                return
            self._initialize_schema()
            _initialized_databases[cache_key] = self._file_identity()

    def _file_identity(self) -> tuple[int, int] | None:
        """返回数据库文件身份，文件被删除或替换后不会命中初始化缓存。"""
        try:
            status = self.path.stat()
        except OSError:
            return None
        return (int(status.st_dev), int(status.st_ino))

    def _initialize_schema(self) -> None:
        """按进程只执行一次建表、升级和旧数据修复。"""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as connection:
                version = int(
                    connection.execute("PRAGMA user_version").fetchone()[0]
                )
                if version >= SCHEMA_VERSION:
                    return
                connection.execute("PRAGMA journal_mode = WAL")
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
                    CREATE TABLE IF NOT EXISTS verification_records (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        case_id TEXT NOT NULL,
                        principal TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        note TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_verification_case_time
                        ON verification_records(case_id, created_at);
                    CREATE TABLE IF NOT EXISTS performance_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        request_id TEXT NOT NULL,
                        client_id TEXT NOT NULL DEFAULT '',
                        component TEXT NOT NULL,
                        operation TEXT NOT NULL,
                        duration_ms REAL NOT NULL,
                        success INTEGER NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_performance_time
                        ON performance_events(created_at);
                    CREATE TABLE IF NOT EXISTS api_clients (
                        client_id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        key_hash TEXT NOT NULL UNIQUE,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        requests_per_minute INTEGER NOT NULL,
                        requests_per_hour INTEGER NOT NULL,
                        max_concurrency INTEGER NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        last_used_at REAL
                    );
                    CREATE TABLE IF NOT EXISTS api_request_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        client_id TEXT NOT NULL,
                        endpoint TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        finished_at REAL,
                        success INTEGER
                    );
                    CREATE INDEX IF NOT EXISTS idx_api_request_client_time
                        ON api_request_log(client_id, created_at);
                    CREATE TABLE IF NOT EXISTS api_active_calls (
                        id INTEGER PRIMARY KEY,
                        client_id TEXT NOT NULL,
                        endpoint TEXT NOT NULL,
                        started_at REAL NOT NULL,
                        expires_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_api_active_client_expiry
                        ON api_active_calls(client_id, expires_at);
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
                performance_columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(performance_events)"
                    ).fetchall()
                }
                if "client_id" not in performance_columns:
                    connection.execute(
                        "ALTER TABLE performance_events "
                        "ADD COLUMN client_id TEXT NOT NULL DEFAULT ''"
                    )
                connection.execute(
                    f"PRAGMA user_version = {SCHEMA_VERSION}"
                )
        except (OSError, sqlite3.Error) as exc:
            raise UsageStoreError(f"无法初始化服务端状态数据库：{exc}") from exc

    @staticmethod
    def _store_error(message: str) -> UsageStoreError:
        """供维护能力模块创建统一异常。"""
        return UsageStoreError(message)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=5,
            isolation_level=None,
        )
        connection.execute("PRAGMA busy_timeout = 5000")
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
        daily_token_limit: int = 0,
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
                daily = connection.execute(
                    """
                    SELECT COALESCE(SUM(prompt_tokens), 0),
                           COALESCE(SUM(completion_tokens), 0),
                           MIN(CASE
                               WHEN COALESCE(prompt_tokens, 0)
                                    + COALESCE(completion_tokens, 0) > 0
                               THEN created_at
                           END)
                    FROM model_usage
                    WHERE principal = ? AND created_at > ?
                    """,
                    (
                        principal,
                        current - MODEL_DAILY_WINDOW_SECONDS,
                    ),
                ).fetchone()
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
        prompt_tokens = int(daily[0] or 0)
        completion_tokens = int(daily[1] or 0)
        token_used = prompt_tokens + completion_tokens
        token_remaining = (
            -1
            if daily_token_limit <= 0
            else max(0, daily_token_limit - token_used)
        )
        token_retry = 0
        if (
            daily_token_limit > 0
            and token_used >= daily_token_limit
            and daily[2] is not None
        ):
            token_retry = max(
                1,
                int(
                    float(daily[2])
                    + MODEL_DAILY_WINDOW_SECONDS
                    - current
                    + 0.999
                ),
            )
        return {
            "used": used,
            "remaining": remaining,
            "quota_retry_after": quota_retry,
            "test_retry_after": test_retry,
            "daily_prompt_tokens": prompt_tokens,
            "daily_completion_tokens": completion_tokens,
            "daily_tokens_used": token_used,
            "daily_token_remaining": token_remaining,
            "daily_token_retry_after": token_retry,
        }

    def reserve_model_call(
        self,
        principal: str,
        limit: int,
        kind: str,
        *,
        cooldown_seconds: int = 0,
        daily_token_limit: int = 0,
        now: float | None = None,
    ) -> UsageReservation:
        """在调用供应商前原子检查并预占一次逻辑调用。"""
        current = time.time() if now is None else now
        cutoff = current - MODEL_WINDOW_SECONDS
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT kind, created_at FROM model_usage
                WHERE principal = ? AND created_at > ?
                ORDER BY created_at
                """,
                (principal, cutoff),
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
            if daily_token_limit > 0:
                daily = connection.execute(
                    """
                    SELECT COALESCE(
                               SUM(COALESCE(prompt_tokens, 0)
                                   + COALESCE(completion_tokens, 0)),
                               0
                           ),
                           MIN(CASE
                               WHEN COALESCE(prompt_tokens, 0)
                                    + COALESCE(completion_tokens, 0) > 0
                               THEN created_at
                           END)
                    FROM model_usage
                    WHERE principal = ? AND created_at > ?
                    """,
                    (
                        principal,
                        current - MODEL_DAILY_WINDOW_SECONDS,
                    ),
                ).fetchone()
                token_used = int(daily[0] or 0)
                if token_used >= daily_token_limit:
                    retry_after = (
                        max(
                            1,
                            int(
                                float(daily[1])
                                + MODEL_DAILY_WINDOW_SECONDS
                                - current
                                + 0.999
                            ),
                        )
                        if daily[1] is not None
                        else int(MODEL_DAILY_WINDOW_SECONDS)
                    )
                    connection.execute("ROLLBACK")
                    return UsageReservation(
                        False,
                        "token_budget_exhausted",
                        len(rows),
                        max(0, limit - len(rows)) if limit > 0 else -1,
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

    @staticmethod
    def api_key_digest(api_key: str) -> str:
        """只生成不可逆摘要；状态库不保存调用方明文密钥。"""
        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()

    @staticmethod
    def _api_limit(value: int, upper: int, name: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise UsageStoreError(f"{name} 必须是整数") from exc
        if number < 0 or number > upper:
            raise UsageStoreError(f"{name} 必须在 0～{upper} 之间")
        return number

    def register_api_client(
        self,
        client_id: str,
        api_key: str,
        *,
        display_name: str | None = None,
        requests_per_minute: int = DEFAULT_API_REQUESTS_PER_MINUTE,
        requests_per_hour: int = DEFAULT_API_REQUESTS_PER_HOUR,
        max_concurrency: int = DEFAULT_API_MAX_CONCURRENCY,
        now: float | None = None,
    ) -> dict[str, object]:
        """登记环境密钥或新调用方，更新密钥时保留已有策略与吊销状态。"""
        clean_id = str(client_id).strip()
        clean_key = str(api_key).strip()
        if (
            not clean_id
            or len(clean_id) > 64
            or any(ord(character) < 32 for character in clean_id)
        ):
            raise UsageStoreError("调用方编号不能为空、不得超过 64 个字符且不能含控制字符")
        if len(clean_key) < 8 or len(clean_key) > 512:
            raise UsageStoreError("API 密钥长度必须在 8～512 个字符之间")
        minute = self._api_limit(
            requests_per_minute, 60_000, "每分钟请求上限"
        )
        hour = self._api_limit(requests_per_hour, 1_000_000, "每小时请求上限")
        concurrency = self._api_limit(
            max_concurrency, 1_000, "并发请求上限"
        )
        current = time.time() if now is None else now
        clean_name = (
            str(display_name).strip()[:100]
            if display_name is not None and str(display_name).strip()
            else clean_id
        )
        key_hash = self.api_key_digest(clean_key)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO api_clients(
                    client_id, display_name, key_hash, enabled,
                    requests_per_minute, requests_per_hour, max_concurrency,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
                ON CONFLICT(client_id) DO UPDATE SET
                    key_hash = excluded.key_hash,
                    updated_at = excluded.updated_at
                """,
                (
                    clean_id,
                    clean_name,
                    key_hash,
                    minute,
                    hour,
                    concurrency,
                    current,
                    current,
                ),
            )
            row = connection.execute(
                """
                SELECT client_id, display_name, enabled, requests_per_minute,
                       requests_per_hour, max_concurrency, created_at,
                       updated_at, last_used_at
                FROM api_clients WHERE client_id = ?
                """,
                (clean_id,),
            ).fetchone()
            connection.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            connection.rollback()
            raise UsageStoreError("该 API 密钥已被其他调用方使用") from exc
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法登记 API 调用方：{exc}") from exc
        finally:
            connection.close()
        return self._api_client_row(row)

    @staticmethod
    def _api_client_row(row: tuple[object, ...]) -> dict[str, object]:
        return {
            "client_id": row[0],
            "display_name": row[1],
            "enabled": bool(row[2]),
            "requests_per_minute": int(row[3]),
            "requests_per_hour": int(row[4]),
            "max_concurrency": int(row[5]),
            "created_at": float(row[6]),
            "updated_at": float(row[7]),
            "last_used_at": row[8],
        }

    def create_api_client(
        self,
        display_name: str,
        *,
        requests_per_minute: int = DEFAULT_API_REQUESTS_PER_MINUTE,
        requests_per_hour: int = DEFAULT_API_REQUESTS_PER_HOUR,
        max_concurrency: int = DEFAULT_API_MAX_CONCURRENCY,
        now: float | None = None,
    ) -> tuple[dict[str, object], str]:
        """创建调用方并返回仅展示一次的随机密钥。"""
        clean_name = str(display_name).strip()
        if not clean_name or len(clean_name) > 100:
            raise UsageStoreError("调用方名称不能为空且不得超过 100 个字符")
        for _ in range(5):
            client_id = "api-" + secrets.token_hex(4)
            api_key = secrets.token_urlsafe(32)
            try:
                record = self.register_api_client(
                    client_id,
                    api_key,
                    display_name=clean_name,
                    requests_per_minute=requests_per_minute,
                    requests_per_hour=requests_per_hour,
                    max_concurrency=max_concurrency,
                    now=now,
                )
                return record, api_key
            except UsageStoreError as exc:
                if "其他调用方" not in str(exc):
                    raise
        raise UsageStoreError("无法生成唯一调用方编号，请重试")

    def authenticate_api_client(
        self, api_key: str, *, now: float | None = None
    ) -> dict[str, object] | None:
        """通过摘要查找有效调用方，不读取或保存浏览器状态。"""
        supplied = str(api_key).strip()
        if len(supplied) < 8 or len(supplied) > 512:
            return None
        digest = self.api_key_digest(supplied)
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT client_id, display_name, enabled, requests_per_minute,
                           requests_per_hour, max_concurrency, created_at,
                           updated_at, last_used_at
                    FROM api_clients WHERE key_hash = ? AND enabled = 1
                    """,
                    (digest,),
                ).fetchone()
                if row is None:
                    return None
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法验证 API 调用方：{exc}") from exc
        return self._api_client_row(row)

    def configure_api_client(
        self,
        client_id: str,
        *,
        enabled: bool,
        requests_per_minute: int,
        requests_per_hour: int,
        max_concurrency: int,
        now: float | None = None,
    ) -> None:
        """原子更新调用方状态和三级限制，吊销后现有密钥立即失效。"""
        minute = self._api_limit(
            requests_per_minute, 60_000, "每分钟请求上限"
        )
        hour = self._api_limit(requests_per_hour, 1_000_000, "每小时请求上限")
        concurrency = self._api_limit(
            max_concurrency, 1_000, "并发请求上限"
        )
        current = time.time() if now is None else now
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    UPDATE api_clients SET
                        enabled = ?, requests_per_minute = ?,
                        requests_per_hour = ?, max_concurrency = ?,
                        updated_at = ?
                    WHERE client_id = ?
                    """,
                    (
                        int(bool(enabled)),
                        minute,
                        hour,
                        concurrency,
                        current,
                        client_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise UsageStoreError("调用方不存在")
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法更新 API 调用方：{exc}") from exc

    def api_client_records(
        self, *, now: float | None = None
    ) -> list[dict[str, object]]:
        """返回不含密钥摘要的调用方状态与最近一分钟、一小时用量。"""
        current = time.time() if now is None else now
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    WITH minute_usage AS (
                        SELECT client_id, COUNT(*) AS used
                        FROM api_request_log
                        WHERE created_at > ?
                        GROUP BY client_id
                    ),
                    hour_usage AS (
                        SELECT client_id, COUNT(*) AS used
                        FROM api_request_log
                        WHERE created_at > ?
                        GROUP BY client_id
                    ),
                    active_usage AS (
                        SELECT client_id, COUNT(*) AS used
                        FROM api_active_calls
                        WHERE expires_at > ?
                        GROUP BY client_id
                    )
                    SELECT c.client_id, c.display_name, c.enabled,
                           c.requests_per_minute, c.requests_per_hour,
                           c.max_concurrency, c.created_at, c.updated_at,
                           c.last_used_at,
                           COALESCE(m.used, 0), COALESCE(h.used, 0),
                           COALESCE(a.used, 0)
                    FROM api_clients AS c
                    LEFT JOIN minute_usage AS m ON m.client_id = c.client_id
                    LEFT JOIN hour_usage AS h ON h.client_id = c.client_id
                    LEFT JOIN active_usage AS a ON a.client_id = c.client_id
                    ORDER BY c.enabled DESC, c.display_name, c.client_id
                    """,
                    (
                        current - API_MINUTE_WINDOW_SECONDS,
                        current - MODEL_WINDOW_SECONDS,
                        current,
                    ),
                ).fetchall()
                records: list[dict[str, object]] = []
                for row in rows:
                    record = self._api_client_row(row[:9])
                    record.update(
                        {
                            "minute_used": int(row[9]),
                            "hour_used": int(row[10]),
                            "active": int(row[11]),
                        }
                    )
                    records.append(record)
        except sqlite3.Error as exc:
            raise UsageStoreError(f"无法读取 API 调用方：{exc}") from exc
        return records

    def reserve_api_request(
        self,
        client_id: str,
        endpoint: str,
        *,
        lease_seconds: int = 180,
        now: float | None = None,
    ) -> ApiReservation:
        """原子检查分钟额度、小时额度与并发数，再写入调用记录和租约。"""
        current = time.time() if now is None else now
        lease = max(5, min(int(lease_seconds), 3_600))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            client = connection.execute(
                """
                SELECT enabled, requests_per_minute, requests_per_hour,
                       max_concurrency
                FROM api_clients WHERE client_id = ?
                """,
                (client_id,),
            ).fetchone()
            if client is None or not client[0]:
                connection.execute("ROLLBACK")
                return ApiReservation(False, "client_disabled")
            minute_limit, hour_limit, concurrency_limit = map(int, client[1:4])
            connection.execute(
                """
                UPDATE api_clients SET last_used_at = ?
                WHERE client_id = ?
                  AND (last_used_at IS NULL OR last_used_at <= ?)
                """,
                (current, client_id, current - 60),
            )
            connection.execute(
                "DELETE FROM api_request_log WHERE created_at <= ?",
                (current - MODEL_WINDOW_SECONDS,),
            )
            connection.execute(
                "DELETE FROM api_active_calls WHERE expires_at <= ?",
                (current,),
            )
            hour_times = [
                float(row[0])
                for row in connection.execute(
                    """
                    SELECT created_at FROM api_request_log
                    WHERE client_id = ? AND created_at > ?
                    ORDER BY created_at
                    """,
                    (client_id, current - MODEL_WINDOW_SECONDS),
                ).fetchall()
            ]
            minute_times = [
                stamp
                for stamp in hour_times
                if stamp > current - API_MINUTE_WINDOW_SECONDS
            ]
            active_ids = [
                int(row[0])
                for row in connection.execute(
                    """
                    SELECT id FROM api_active_calls
                    WHERE client_id = ? AND expires_at > ?
                    ORDER BY started_at
                    """,
                    (client_id, current),
                ).fetchall()
            ]
            minute_used = len(minute_times)
            hour_used = len(hour_times)
            active = len(active_ids)

            def denied(reason: str, retry: int) -> ApiReservation:
                connection.execute("ROLLBACK")
                return ApiReservation(
                    False,
                    reason,
                    max(1, retry),
                    minute_limit,
                    minute_used,
                    0 if minute_limit > 0 else -1,
                    hour_limit,
                    hour_used,
                    0 if hour_limit > 0 else -1,
                    concurrency_limit,
                    active,
                    0 if concurrency_limit > 0 else -1,
                )

            if minute_limit > 0 and minute_used >= minute_limit:
                return denied(
                    "minute_limit",
                    int(
                        minute_times[0]
                        + API_MINUTE_WINDOW_SECONDS
                        - current
                        + 0.999
                    ),
                )
            if hour_limit > 0 and hour_used >= hour_limit:
                return denied(
                    "hour_limit",
                    int(hour_times[0] + MODEL_WINDOW_SECONDS - current + 0.999),
                )
            if concurrency_limit > 0 and active >= concurrency_limit:
                return denied("concurrency_limit", 1)
            cursor = connection.execute(
                """
                INSERT INTO api_request_log(client_id, endpoint, created_at)
                VALUES (?, ?, ?)
                """,
                (client_id, str(endpoint)[:100], current),
            )
            event_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO api_active_calls(
                    id, client_id, endpoint, started_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (event_id, client_id, str(endpoint)[:100], current, current + lease),
            )
            connection.execute("COMMIT")
            return ApiReservation(
                True,
                "",
                0,
                minute_limit,
                minute_used + 1,
                max(0, minute_limit - minute_used - 1)
                if minute_limit > 0
                else -1,
                hour_limit,
                hour_used + 1,
                max(0, hour_limit - hour_used - 1)
                if hour_limit > 0
                else -1,
                concurrency_limit,
                active + 1,
                max(0, concurrency_limit - active - 1)
                if concurrency_limit > 0
                else -1,
                event_id,
            )
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法预占 API 调用额度：{exc}") from exc
        finally:
            connection.close()

    def finish_api_request(
        self,
        event_id: int | None,
        *,
        success: bool,
        now: float | None = None,
    ) -> None:
        """结束调用并立即释放并发名额；调用记录只保留一小时。"""
        if event_id is None:
            return
        current = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE api_request_log SET finished_at = ?, success = ? WHERE id = ?",
                (current, int(success), event_id),
            )
            connection.execute(
                "DELETE FROM api_active_calls WHERE id = ?",
                (event_id,),
            )
            connection.execute("COMMIT")
        except sqlite3.Error as exc:
            connection.rollback()
            raise UsageStoreError(f"无法结束 API 调用记录：{exc}") from exc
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
        cutoff = rolling_window_cutoff(days, current)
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
                    WHERE created_at >= ?
                      AND kind IN ('chat', 'diagnosis')
                      AND success IS NOT NULL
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

    def feedback_summary(
        self,
        *,
        days: int | None = None,
        now: float | None = None,
    ) -> dict[str, int]:
        where = ""
        params: tuple[object, ...] = ()
        if days is not None:
            cutoff = rolling_window_cutoff(
                days,
                time.time() if now is None else now,
            )
            where = " WHERE created_at >= ?"
            params = (cutoff,)
        try:
            with self._connection() as connection:
                row = connection.execute(
                    f"""
                    SELECT COUNT(*), COALESCE(SUM(CASE WHEN helpful = 1 THEN 1 ELSE 0 END), 0)
                    FROM feedback
                    {where}
                    """,
                    params,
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

    def record_verification(
        self,
        case_id: str,
        principal: str,
        outcome: str,
        note: str = "",
        *,
        now: float | None = None,
    ) -> int:
        """记录现场对候选案例的确认、否定或未决结果。"""
        clean_case = str(case_id).strip()[:100]
        clean_outcome = str(outcome).strip().lower()
        if not clean_case:
            raise ValueError("案例编号不能为空。")
        if clean_outcome not in {"confirmed", "rejected", "uncertain"}:
            raise ValueError("现场验证结果必须是确认、否定或未决。")
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO verification_records(
                        case_id, principal, outcome, note, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        clean_case,
                        str(principal).strip()[:100] or "unknown",
                        clean_outcome,
                        str(note).strip()[:500],
                        time.time() if now is None else now,
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.Error as exc:
            raise UsageStoreError(
                f"无法记录现场验证结果：{exc}"
            ) from exc

    def verification_summary(
        self,
        *,
        days: int | None = None,
        now: float | None = None,
    ) -> list[dict[str, object]]:
        """按案例汇总现场验证次数，可选滚动时间窗口。"""
        where = ""
        params: tuple[object, ...] = ()
        if days is not None:
            cutoff = rolling_window_cutoff(
                days,
                time.time() if now is None else now,
            )
            where = " WHERE created_at >= ?"
            params = (cutoff,)
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    f"""
                    SELECT case_id,
                           COUNT(*) AS total,
                           SUM(CASE WHEN outcome = 'confirmed' THEN 1 ELSE 0 END),
                           SUM(CASE WHEN outcome = 'rejected' THEN 1 ELSE 0 END),
                           SUM(CASE WHEN outcome = 'uncertain' THEN 1 ELSE 0 END),
                           MAX(created_at)
                    FROM verification_records
                    {where}
                    GROUP BY case_id
                    ORDER BY total DESC, case_id
                    """,
                    params,
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(
                f"无法读取现场验证汇总：{exc}"
            ) from exc
        return [
            {
                "case_id": row[0],
                "total": int(row[1]),
                "confirmed": int(row[2]),
                "rejected": int(row[3]),
                "uncertain": int(row[4]),
                "last_verified_at": row[5],
            }
            for row in rows
        ]

    def verification_records(
        self,
        *,
        case_id: str = "",
        limit: int = 200,
    ) -> list[dict[str, object]]:
        """返回不含问答正文的现场验证记录。"""
        safe_limit = max(1, min(int(limit), 5_000))
        try:
            with self._connection() as connection:
                if case_id:
                    rows = connection.execute(
                        """
                        SELECT id, case_id, principal, outcome, note, created_at
                        FROM verification_records
                        WHERE case_id = ?
                        ORDER BY created_at DESC LIMIT ?
                        """,
                        (str(case_id)[:100], safe_limit),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """
                        SELECT id, case_id, principal, outcome, note, created_at
                        FROM verification_records
                        ORDER BY created_at DESC LIMIT ?
                        """,
                        (safe_limit,),
                    ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(
                f"无法读取现场验证记录：{exc}"
            ) from exc
        return [
            {
                "id": int(row[0]),
                "case_id": row[1],
                "principal": row[2],
                "outcome": row[3],
                "note": row[4],
                "created_at": row[5],
            }
            for row in rows
        ]

    def record_performance(
        self,
        request_id: str,
        component: str,
        operation: str,
        duration_ms: float,
        *,
        client_id: str = "",
        success: bool,
        now: float | None = None,
    ) -> None:
        """记录不含正文的阶段耗时，用于接口和模型链路分位统计。"""
        safe_request = "".join(
            char
            for char in str(request_id or "")
            if char.isalnum() or char in "-_."
        )[:64]
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO performance_events(
                        request_id, client_id, component, operation,
                        duration_ms, success, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        safe_request,
                        str(client_id).strip()[:100],
                        str(component).strip()[:50] or "unknown",
                        str(operation).strip()[:80] or "unknown",
                        max(0.0, float(duration_ms)),
                        int(bool(success)),
                        time.time() if now is None else now,
                    ),
                )
        except (sqlite3.Error, TypeError, ValueError) as exc:
            raise UsageStoreError(
                f"无法记录性能指标：{exc}"
            ) from exc

    def performance_summary(
        self,
        days: int = 30,
        *,
        now: float | None = None,
    ) -> list[dict[str, object]]:
        """按组件和操作汇总平均、P50、P95 与最大耗时。"""
        current = time.time() if now is None else now
        cutoff = rolling_window_cutoff(days, current)
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT component, operation, duration_ms, success
                    FROM performance_events
                    WHERE created_at >= ?
                    ORDER BY component, operation, duration_ms
                    """,
                    (cutoff,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(
                f"无法读取性能指标：{exc}"
            ) from exc
        grouped: dict[tuple[str, str], list[tuple[float, int]]] = {}
        for component, operation, duration, success in rows:
            grouped.setdefault((str(component), str(operation)), []).append(
                (float(duration), int(success))
            )

        def percentile(values: list[float], ratio: float) -> float:
            if not values:
                return 0.0
            index = min(
                len(values) - 1,
                max(0, int(ratio * len(values) + 0.999999) - 1),
            )
            return values[index]

        summary: list[dict[str, object]] = []
        for (component, operation), values in sorted(grouped.items()):
            durations = sorted(value for value, _ in values)
            calls = len(values)
            summary.append(
                {
                    "component": component,
                    "operation": operation,
                    "calls": calls,
                    "success": sum(success for _, success in values),
                    "average_ms": round(
                        sum(durations) / calls,
                        2,
                    ),
                    "p50_ms": round(percentile(durations, 0.50), 2),
                    "p95_ms": round(percentile(durations, 0.95), 2),
                    "max_ms": round(durations[-1], 2),
                }
            )
        return summary

    def performance_trace(
        self,
        request_id: str,
        *,
        client_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, object]]:
        """按安全请求编号返回阶段耗时链路，不包含正文或认证信息。"""
        safe_request = "".join(
            char
            for char in str(request_id or "")
            if char.isalnum() or char in "-_."
        )[:64]
        if not safe_request:
            return []
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT component, operation, duration_ms, success, created_at
                    FROM performance_events
                    WHERE request_id = ?
                      AND (? IS NULL OR client_id = ?)
                    ORDER BY created_at, id
                    LIMIT ?
                    """,
                    (
                        safe_request,
                        client_id,
                        client_id,
                        max(1, min(int(limit), 500)),
                    ),
                ).fetchall()
        except sqlite3.Error as exc:
            raise UsageStoreError(
                f"无法读取请求性能链路：{exc}"
            ) from exc
        return [
            {
                "component": row[0],
                "operation": row[1],
                "duration_ms": round(float(row[2]), 2),
                "success": bool(row[3]),
                "created_at": row[4],
            }
            for row in rows
        ]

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
