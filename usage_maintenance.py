# -*- coding: utf-8 -*-
"""状态数据库的备份、清理、统计与评测样本维护。"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from usage_store_constants import MODEL_WINDOW_SECONDS


class UsageMaintenanceMixin:
    """由 UsageStore 继承的维护能力；依赖宿主提供连接和错误类型。"""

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
            raise self._store_error(
                f"无法生成状态数据库备份：{exc}"
            ) from exc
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
        model_usage_days: int = 90,
        verification_days: int = 365,
        performance_days: int = 30,
        now: float | None = None,
    ) -> dict[str, int]:
        """清理过期运行数据和多余未发布快照，已发布版本永不自动删除。"""
        current = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            usage = connection.execute(
                "DELETE FROM model_usage WHERE created_at < ?",
                (
                    current
                    - max(1, int(model_usage_days)) * 86_400,
                ),
            ).rowcount
            api_requests = connection.execute(
                "DELETE FROM api_request_log WHERE created_at <= ?",
                (current - MODEL_WINDOW_SECONDS,),
            ).rowcount
            api_leases = connection.execute(
                "DELETE FROM api_active_calls WHERE expires_at <= ?",
                (current,),
            ).rowcount
            audit = connection.execute(
                "DELETE FROM audit_events WHERE created_at < ?",
                (current - max(1, int(audit_days)) * 86_400,),
            ).rowcount
            feedback = connection.execute(
                "DELETE FROM feedback WHERE created_at < ?",
                (current - max(1, int(feedback_days)) * 86_400,),
            ).rowcount
            verifications = connection.execute(
                "DELETE FROM verification_records WHERE created_at < ?",
                (current - max(1, int(verification_days)) * 86_400,),
            ).rowcount
            performances = connection.execute(
                "DELETE FROM performance_events WHERE created_at < ?",
                (current - max(1, int(performance_days)) * 86_400,),
            ).rowcount
            keep = max(
                1,
                min(int(keep_unpublished_versions), 500),
            )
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
                "api_request_log": max(0, api_requests),
                "api_active_calls": max(0, api_leases),
                "audit_events": max(0, audit),
                "feedback": max(0, feedback),
                "verification_records": max(0, verifications),
                "performance_events": max(0, performances),
                "knowledge_versions": max(0, versions),
            }
        except sqlite3.Error as exc:
            connection.rollback()
            raise self._store_error(
                f"无法清理状态数据库：{exc}"
            ) from exc
        finally:
            connection.close()

    def state_stats(self) -> dict[str, int]:
        try:
            with self._connection() as connection:
                versions, version_bytes = connection.execute(
                    "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) "
                    "FROM knowledge_versions"
                ).fetchone()
                feedback = connection.execute(
                    "SELECT COUNT(*) FROM feedback"
                ).fetchone()[0]
                audit = connection.execute(
                    "SELECT COUNT(*) FROM audit_events"
                ).fetchone()[0]
                usage = connection.execute(
                    "SELECT COUNT(*) FROM model_usage"
                ).fetchone()[0]
                api_clients = connection.execute(
                    "SELECT COUNT(*) FROM api_clients"
                ).fetchone()[0]
                api_requests = connection.execute(
                    "SELECT COUNT(*) FROM api_request_log"
                ).fetchone()[0]
                verifications = connection.execute(
                    "SELECT COUNT(*) FROM verification_records"
                ).fetchone()[0]
                performances = connection.execute(
                    "SELECT COUNT(*) FROM performance_events"
                ).fetchone()[0]
        except sqlite3.Error as exc:
            raise self._store_error(
                f"无法读取状态数据库统计：{exc}"
            ) from exc
        return {
            "knowledge_versions": int(versions),
            "knowledge_version_bytes": int(version_bytes),
            "feedback": int(feedback),
            "audit_events": int(audit),
            "model_usage": int(usage),
            "api_clients": int(api_clients),
            "api_request_log": int(api_requests),
            "verification_records": int(verifications),
            "performance_events": int(performances),
        }

    def save_evaluation_sample(
        self,
        message_id: str,
        principal: str,
        query: str,
        answer: str,
        references: list[str],
        model: str,
        *,
        now: float | None = None,
    ) -> None:
        """仅由用户主动确认后保存脱敏评测样本。"""
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO evaluation_samples(
                        message_id, principal, query, answer,
                        references_json, model, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(message_id) DO UPDATE SET
                        query = excluded.query,
                        answer = excluded.answer,
                        references_json = excluded.references_json,
                        model = excluded.model
                    """,
                    (
                        message_id,
                        principal[:100],
                        query[:4_000],
                        answer[:20_000],
                        json.dumps(
                            references[:20],
                            ensure_ascii=False,
                        ),
                        model[:200],
                        time.time() if now is None else now,
                    ),
                )
        except sqlite3.Error as exc:
            raise self._store_error(
                f"无法保存评测样本：{exc}"
            ) from exc

    def evaluation_samples(
        self,
        limit: int = 500,
    ) -> list[dict[str, object]]:
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    "SELECT message_id, query, answer, references_json, "
                    "model, created_at FROM evaluation_samples "
                    "ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(limit, 5_000)),),
                ).fetchall()
        except sqlite3.Error as exc:
            raise self._store_error(
                f"无法读取评测样本：{exc}"
            ) from exc
        return [
            {
                "message_id": row[0],
                "query": row[1],
                "answer": row[2],
                "references": json.loads(row[3]),
                "model": row[4],
                "created_at": row[5],
            }
            for row in rows
        ]
