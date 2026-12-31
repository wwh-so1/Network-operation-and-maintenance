# -*- coding: utf-8 -*-
"""持久化调用额度与登录锁定测试。"""

from __future__ import annotations

import sys
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from usage_store import (  # noqa: E402
    SCHEMA_VERSION,
    UsageStore,
    UsageStoreError,
)
from quality_ui import (  # noqa: E402
    feedback_csv,
    state_backup_filename,
    summarize_model_metrics,
)
from metrics_policy import evaluate_metric_alerts  # noqa: E402
from pilot_report import build_pilot_report, render_pilot_markdown  # noqa: E402
from scripts.check_metrics import env_float  # noqa: E402
from state_helpers import (  # noqa: E402
    METRICS_WRITE_WARNING,
    finish_model_call_safely,
    record_audit_safely,
)


class UsageStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "state.sqlite3"
        self.store = UsageStore(self.path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_state_backup_filename_uses_local_timestamp(self) -> None:
        self.assertEqual(
            state_backup_filename(datetime(2026, 12, 19, 23, 59, 58)),
            "console-state-20261219-235958.sqlite3",
        )

    def test_state_helper_failures_do_not_break_completed_actions(self) -> None:
        class BrokenStore:
            def finish_model_call(self, *args, **kwargs):
                raise UsageStoreError("database locked")

            def record_audit(self, *args, **kwargs):
                raise UsageStoreError("database locked")

        store = BrokenStore()
        with self.assertLogs("state_helpers", level="WARNING") as logs:
            warning = finish_model_call_safely(
                store,
                1,
                model="demo",
                duration_ms=10,
                attempts=1,
                success=True,
                usage=None,
            )
            self.assertFalse(
                record_audit_safely(store, "admin", "test_action", {})
            )
        output = "\n".join(logs.output)
        self.assertEqual(warning, METRICS_WRITE_WARNING)
        self.assertIn("error_type=UsageStoreError", output)
        self.assertNotIn("database locked", output)

    def test_model_metrics_summary_emits_success_and_latency_alerts(self) -> None:
        summary = summarize_model_metrics(
            [
                {
                    "calls": 10,
                    "success": 7,
                    "avg_duration_ms": 40_000,
                    "avg_attempts": 2,
                    "prompt_tokens": 1000,
                    "completion_tokens": 500,
                }
            ],
            success_rate_threshold=0.9,
            slow_duration_ms=30_000,
        )
        self.assertEqual(summary["calls"], 10)
        self.assertAlmostEqual(float(summary["success_rate"]), 0.7)
        self.assertEqual(len(summary["alerts"]), 2)
        self.assertIn("成功率", summary["alerts"][0])
        self.assertIn("平均耗时", summary["alerts"][1])

    def test_field_verification_results_are_aggregated_by_case(self) -> None:
        self.store.record_verification(
            "INET-01",
            "alice",
            "confirmed",
            "检查发现默认路由缺失",
            now=1_000,
        )
        self.store.record_verification(
            "INET-01",
            "bob",
            "rejected",
            "",
            now=1_001,
        )
        self.store.record_verification(
            "INET-01",
            "carol",
            "uncertain",
            "等待现场确认",
            now=1_002,
        )
        summary = self.store.verification_summary()
        self.assertEqual(summary[0]["case_id"], "INET-01")
        self.assertEqual(summary[0]["confirmed"], 1)
        self.assertEqual(summary[0]["rejected"], 1)
        self.assertEqual(summary[0]["uncertain"], 1)
        records = self.store.verification_records(case_id="INET-01")
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["principal"], "carol")
        with self.assertRaises(ValueError):
            self.store.record_verification(
                "INET-01",
                "alice",
                "invalid",
            )

    def test_performance_events_report_percentile_latency(self) -> None:
        for index in range(1, 101):
            self.store.record_performance(
                f"request-{index}",
                "api",
                "diagnose.retrieve",
                float(index),
                success=index % 10 != 0,
                now=1_000 + index,
            )
        summary = self.store.performance_summary(30, now=2_000)
        self.assertEqual(len(summary), 1)
        item = summary[0]
        self.assertEqual(item["calls"], 100)
        self.assertEqual(item["success"], 90)
        self.assertEqual(item["p50_ms"], 50.0)
        self.assertEqual(item["p95_ms"], 95.0)
        self.assertEqual(item["max_ms"], 100.0)
        trace = self.store.performance_trace("request-42")
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["operation"], "diagnose.retrieve")
        self.assertEqual(self.store.performance_trace("not-found"), [])

    def test_performance_trace_is_scoped_to_authenticated_client(self) -> None:
        self.store.record_performance(
            "shared-id",
            "api",
            "client-a.retrieve",
            10,
            success=True,
            client_id="client-a",
            now=1_000,
        )
        self.store.record_performance(
            "shared-id",
            "api",
            "client-b.retrieve",
            20,
            success=True,
            client_id="client-b",
            now=1_001,
        )
        trace = self.store.performance_trace(
            "shared-id",
            client_id="client-a",
        )
        self.assertEqual([item["operation"] for item in trace], ["client-a.retrieve"])
        self.assertEqual(
            self.store.performance_trace("shared-id", client_id="client-c"),
            [],
        )

    def test_metric_environment_fallback_handles_invalid_number(self) -> None:
        with patch.dict(os.environ, {"TEST_INVALID_FLOAT": "not-a-number"}):
            self.assertEqual(env_float("TEST_INVALID_FLOAT", 12.5), 12.5)

    def test_metric_alert_policy_detects_model_and_p95_regressions(self) -> None:
        result = evaluate_metric_alerts(
            [
                {
                    "calls": 10,
                    "success": 8,
                    "avg_duration_ms": 40_000,
                }
            ],
            [
                {
                    "component": "api",
                    "operation": "diagnose.retrieve",
                    "calls": 10,
                    "p95_ms": 35_000,
                }
            ],
            min_success_rate=0.9,
            max_avg_ms=30_000,
            max_p95_ms=30_000,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["alerts"]), 3)
        self.assertIn("P95", result["alerts"][2])

    def test_pilot_report_aggregates_metadata_without_content(self) -> None:
        self.store.record_verification(
            "DNS-01",
            "alice",
            "rejected",
            "现场并未发现 DNS 问题",
            now=1_000,
        )
        self.store.record_performance(
            "request-1",
            "api",
            "diagnose.retrieve",
            120,
            success=True,
            now=1_001,
        )
        report = build_pilot_report(self.store, 30, now=1_100)
        self.assertIn("DNS-01", report["review_priority"])
        markdown = render_pilot_markdown(report)
        self.assertIn("# 团队试运行汇总", markdown)
        self.assertIn("DNS-01", markdown)
        self.assertIn("确认率（已决）：0.0%", markdown)
        self.assertIn("未决占比：0.0%", markdown)
        self.assertNotIn("现场并未发现", markdown)

    def test_schema_migration_runs_once_per_database_path(self) -> None:
        path = Path(self.temp_dir.name) / "migration-once.sqlite3"
        calls = 0
        original = UsageStore._initialize_schema

        def tracked(store):
            nonlocal calls
            calls += 1
            return original(store)

        with patch.object(UsageStore, "_initialize_schema", tracked):
            UsageStore(path)
            UsageStore(path)
        self.assertEqual(calls, 1)
        connection = sqlite3.connect(path)
        try:
            version = connection.execute(
                "PRAGMA user_version"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(version, SCHEMA_VERSION)

    def test_version_one_database_upgrades_verification_schema(self) -> None:
        path = Path(self.temp_dir.name) / "version-one.sqlite3"
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA user_version = 1")
            connection.commit()
        finally:
            connection.close()
        store = UsageStore(path)
        store.record_verification(
            "DNS-01",
            "alice",
            "confirmed",
            now=1_000,
        )
        self.assertEqual(store.verification_summary()[0]["confirmed"], 1)
        connection = sqlite3.connect(path)
        try:
            version = connection.execute(
                "PRAGMA user_version"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(version, SCHEMA_VERSION)

    def test_version_three_database_adds_client_scoped_performance_column(self) -> None:
        path = Path(self.temp_dir.name) / "version-three.sqlite3"
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                """
                CREATE TABLE performance_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    component TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    success INTEGER NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            connection.execute("PRAGMA user_version = 3")
            connection.commit()
        finally:
            connection.close()
        store = UsageStore(path)
        store.record_performance(
            "trace-v4",
            "api",
            "diagnose",
            20,
            success=True,
            client_id="client-a",
            now=1_000,
        )
        trace = store.performance_trace(
            "trace-v4",
            client_id="client-a",
        )
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["operation"], "diagnose")

    def test_deleted_database_is_initialized_again(self) -> None:
        path = Path(self.temp_dir.name) / "recreated.sqlite3"
        first = UsageStore(path)
        first.reserve_model_call("user-a", 10, "chat", now=1_000)
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
        recreated = UsageStore(path)
        reservation = recreated.reserve_model_call(
            "user-a",
            10,
            "chat",
            now=1_001,
        )
        self.assertTrue(reservation.allowed)

    def test_quota_persists_across_store_and_session_instances(self) -> None:
        first = self.store.reserve_model_call("user-a", 1, "chat", now=1000)
        self.assertTrue(first.allowed)
        second_store = UsageStore(self.path)
        second = second_store.reserve_model_call("user-b", 1, "chat", now=1001)
        self.assertTrue(second.allowed, "不同账号的额度应相互独立")
        blocked = second_store.reserve_model_call("user-a", 1, "chat", now=1002)
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "quota_exhausted")
        self.assertEqual(blocked.retry_after, 3598)
        after_window = second_store.reserve_model_call(
            "user-a", 1, "chat", now=4601
        )
        self.assertTrue(after_window.allowed)

    def test_concurrent_reservations_do_not_exceed_quota(self) -> None:
        barrier = threading.Barrier(12)
        allowed: list[bool] = []
        lock = threading.Lock()

        def reserve() -> None:
            barrier.wait()
            result = self.store.reserve_model_call(
                "concurrent-user",
                5,
                "chat",
                now=1_000,
            )
            with lock:
                allowed.append(result.allowed)

        threads = [
            threading.Thread(target=reserve)
            for _ in range(12)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(allowed), 5)

    def test_test_call_has_cooldown_and_counts_toward_quota(self) -> None:
        first = self.store.reserve_model_call(
            "user-a", 3, "test", cooldown_seconds=60, now=1000
        )
        self.assertTrue(first.allowed)
        cooldown = self.store.reserve_model_call(
            "user-a", 3, "test", cooldown_seconds=60, now=1010
        )
        self.assertFalse(cooldown.allowed)
        self.assertEqual(cooldown.reason, "test_cooldown")
        snapshot = self.store.usage_snapshot(
            "user-a", 3, cooldown_seconds=60, now=1010
        )
        self.assertEqual(snapshot["used"], 1)
        self.assertEqual(snapshot["remaining"], 2)
        self.assertEqual(snapshot["test_retry_after"], 50)

    def test_login_failures_lock_persist_and_success_clears(self) -> None:
        for index in range(4):
            remaining, locked = self.store.record_login_failure(
                "shared-access", now=1000 + index
            )
            self.assertGreater(remaining, 0)
            self.assertEqual(locked, 0)
        remaining, locked = self.store.record_login_failure(
            "shared-access", now=1004
        )
        self.assertEqual(remaining, 0)
        self.assertEqual(locked, 60)
        self.assertEqual(
            self.store.login_retry_after("shared-access", now=1005), 59
        )
        self.store.clear_login_failures("shared-access")
        self.assertEqual(
            self.store.login_retry_after("shared-access", now=1005), 0
        )

    def test_feedback_export_contains_only_metadata(self) -> None:
        self.store.save_feedback(
            "message-1",
            "alice",
            True,
            ["INET-01", "DNS-01"],
            "model-a",
            now=1000,
        )
        self.store.save_feedback(
            "message-2",
            "bob",
            False,
            [],
            "model-b",
            now=1001,
        )
        self.assertEqual(
            self.store.feedback_summary(), {"total": 2, "helpful": 1}
        )
        records = self.store.feedback_records()
        self.assertEqual(
            set(records[0]),
            {"message_id", "principal", "helpful", "references", "model", "created_at"},
        )
        exported = feedback_csv(records).decode("utf-8-sig")
        self.assertIn("有帮助", exported)
        self.assertIn("INET-01", exported)
        self.assertIn("未解决", exported)
        self.assertNotIn("回答正文", exported)

    def test_feedback_and_verification_support_rolling_window(self) -> None:
        now = 10_000_000.0
        old = now - 31 * 86_400
        recent = now - 2 * 86_400
        self.store.save_feedback(
            "message-old",
            "alice",
            True,
            ["INET-01"],
            "model-a",
            now=old,
        )
        self.store.save_feedback(
            "message-new",
            "bob",
            False,
            ["DNS-01"],
            "model-a",
            now=recent,
        )
        self.store.record_verification(
            "INET-01",
            "alice",
            "confirmed",
            now=old,
        )
        self.store.record_verification(
            "DNS-01",
            "bob",
            "rejected",
            now=recent,
        )

        self.assertEqual(
            self.store.feedback_summary(),
            {"total": 2, "helpful": 1},
        )
        self.assertEqual(
            self.store.feedback_summary(days=30, now=now),
            {"total": 1, "helpful": 0},
        )
        self.assertEqual(len(self.store.verification_summary()), 2)
        windowed = self.store.verification_summary(days=30, now=now)
        self.assertEqual(len(windowed), 1)
        self.assertEqual(windowed[0]["case_id"], "DNS-01")
        self.assertEqual(windowed[0]["rejected"], 1)

    def test_knowledge_versions_are_deduplicated_and_downloadable(self) -> None:
        content = b'{"categories": [], "faults": []}'
        first = self.store.save_knowledge_version(
            content,
            "team-kb.json",
            "admin",
            12,
            3,
            "首版",
            now=2000,
        )
        self.assertTrue(first["created"])
        second = self.store.save_knowledge_version(
            content,
            "renamed.json",
            "admin-2",
            12,
            3,
            "更新说明",
            now=2001,
        )
        self.assertFalse(second["created"])
        self.assertEqual(first["digest"], second["digest"])
        versions = self.store.list_knowledge_versions()
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["filename"], "renamed.json")
        self.assertEqual(versions[0]["note"], "更新说明")
        loaded = self.store.load_knowledge_version(str(first["digest"]))
        assert loaded is not None
        self.assertEqual(loaded["content"], content)
        self.assertEqual(loaded["case_count"], 12)
        self.assertTrue(
            self.store.publish_knowledge_version(
                str(first["digest"]), "admin", now=2100
            )
        )
        published = self.store.published_knowledge_version()
        assert published is not None
        self.assertEqual(published["digest"], first["digest"])
        self.assertTrue(published["is_published"])
        second_content = b'{"categories":[1],"faults":[1,2]}'
        second_version = self.store.save_knowledge_version(
            second_content, "v2.json", "admin", 2, 1, "第二版", now=2200
        )
        self.assertTrue(
            self.store.publish_knowledge_version(
                str(second_version["digest"]), "admin-2", now=2300
            )
        )
        versions = self.store.list_knowledge_versions()
        self.assertEqual(
            [item["digest"] for item in versions if item["is_published"]],
            [second_version["digest"]],
        )
        self.store.unpublish_knowledge_version()
        self.assertIsNone(self.store.published_knowledge_version())
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(
                "UPDATE knowledge_versions SET content = ? WHERE digest = ?",
                (b"tampered", second_version["digest"]),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(UsageStoreError) as caught:
            self.store.load_knowledge_version(str(second_version["digest"]))
        self.assertIn("摘要不一致", str(caught.exception))

    def test_audit_log_keeps_action_metadata(self) -> None:
        self.store.record_audit(
            "admin",
            "model_config_saved",
            {"model": "demo", "tested": True},
            now=3000,
        )
        records = self.store.audit_records()
        self.assertEqual(records[0]["principal"], "admin")
        self.assertEqual(records[0]["action"], "model_config_saved")
        self.assertEqual(
            records[0]["details"], {"model": "demo", "tested": True}
        )

    def test_retention_keeps_published_version_and_backup_is_consistent(self) -> None:
        current = 10_000_000.0
        published = self.store.save_knowledge_version(
            b'{"version":0}', "published.json", "admin", 1, 1, now=1
        )
        self.store.publish_knowledge_version(
            str(published["digest"]), "admin", now=2
        )
        for index in range(1, 4):
            self.store.save_knowledge_version(
                json.dumps({"version": index}).encode(),
                f"old-{index}.json",
                "admin",
                1,
                1,
                now=100 + index,
            )
        self.store.record_audit("admin", "old", {}, now=1)
        self.store.record_audit("admin", "new", {}, now=current)
        self.store.register_api_client(
            "old-client",
            "old-client-secret",
            requests_per_minute=10,
            requests_per_hour=10,
            max_concurrency=1,
            now=1,
        )
        self.store.reserve_api_request(
            "old-client", "diagnose", lease_seconds=5, now=1
        )
        self.store.reserve_model_call("old-user", 10, "chat", now=1)
        removed = self.store.prune_inactive_data(
            audit_days=30,
            feedback_days=30,
            keep_unpublished_versions=1,
            model_usage_days=30,
            now=current,
        )
        self.assertEqual(removed["audit_events"], 1)
        self.assertEqual(removed["knowledge_versions"], 2)
        self.assertEqual(removed["api_request_log"], 1)
        self.assertEqual(removed["api_active_calls"], 1)
        self.assertEqual(removed["model_usage"], 1)
        metadata = self.store.published_knowledge_version_metadata()
        assert metadata is not None
        self.assertEqual(metadata["digest"], published["digest"])
        self.assertEqual(len(self.store.list_knowledge_versions()), 2)

        backup_path = Path(self.temp_dir.name) / "backup.sqlite3"
        backup_path.write_bytes(self.store.backup_database())
        backup_store = UsageStore(backup_path)
        restored = backup_store.published_knowledge_version_metadata()
        assert restored is not None
        self.assertEqual(restored["digest"], published["digest"])
        self.assertEqual(backup_store.state_stats()["knowledge_versions"], 2)

    def test_model_call_metrics_record_outcome_and_tokens(self) -> None:
        event = self.store.reserve_model_call("user-a", 10, "chat", now=1000)
        self.store.finish_model_call(
            event.event_id,
            model="demo-model",
            duration_ms=1250,
            attempts=2,
            success=True,
            usage={"prompt_tokens": 12, "completion_tokens": 5},
            now=1001,
        )
        metrics = self.store.model_call_metrics(30, now=1002)
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0]["calls"], 1)
        self.assertEqual(metrics[0]["success"], 1)
        self.assertEqual(metrics[0]["avg_attempts"], 2)
        self.assertEqual(metrics[0]["completion_tokens"], 5)

    def test_model_usage_persists_beyond_hour_and_daily_budget_recovers(self) -> None:
        event = self.store.reserve_model_call(
            "token-user",
            10,
            "chat",
            daily_token_limit=100,
            now=1_000,
        )
        self.assertTrue(event.allowed)
        self.store.finish_model_call(
            event.event_id,
            model="token-model",
            duration_ms=500,
            attempts=1,
            success=True,
            usage={"prompt_tokens": 70, "completion_tokens": 50},
            now=1_001,
        )
        snapshot = self.store.usage_snapshot(
            "token-user",
            10,
            daily_token_limit=100,
            now=5_000,
        )
        self.assertEqual(snapshot["used"], 0)
        self.assertEqual(snapshot["daily_tokens_used"], 120)
        self.assertEqual(snapshot["daily_token_remaining"], 0)
        self.assertEqual(self.store.state_stats()["model_usage"], 1)

        blocked = self.store.reserve_model_call(
            "token-user",
            10,
            "chat",
            daily_token_limit=100,
            now=5_001,
        )
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "token_budget_exhausted")
        self.assertEqual(blocked.retry_after, 82_399)

        recovered = self.store.reserve_model_call(
            "token-user",
            10,
            "chat",
            daily_token_limit=100,
            now=87_401,
        )
        self.assertTrue(recovered.allowed)

    def test_diagnosis_analysis_is_included_in_model_metrics(self) -> None:
        event = self.store.reserve_model_call(
            "user-a", 10, "diagnosis", now=1_000
        )
        self.store.finish_model_call(
            event.event_id,
            model="diagnosis-model",
            duration_ms=800,
            attempts=1,
            success=True,
            usage={"prompt_tokens": 20, "completion_tokens": 12},
            now=1_001,
        )
        metrics = self.store.model_call_metrics(30, now=1_002)
        self.assertEqual(metrics[0]["model"], "diagnosis-model")
        self.assertEqual(metrics[0]["calls"], 1)
        self.assertEqual(metrics[0]["prompt_tokens"], 20)

    def test_review_workflow_and_opt_in_evaluation_sample(self) -> None:
        saved = self.store.save_knowledge_version(
            b'{"version":1}', "draft.json", "editor", 1, 1, now=100
        )
        digest = str(saved["digest"])
        self.assertTrue(self.store.submit_knowledge_version(digest, "editor", "请审核", now=101))
        self.assertEqual(
            self.store.load_knowledge_version(digest)["review_status"], "review"
        )
        self.assertTrue(self.store.review_knowledge_version(digest, "reviewer", True, "通过", now=102))
        published = self.store.published_knowledge_version()
        assert published is not None
        self.assertEqual(published["review_status"], "published")
        self.store.save_evaluation_sample(
            "m-1", "alice", "VLAN 不通", "先检查 Trunk", ["VLAN-01"], "demo", now=103
        )
        samples = self.store.evaluation_samples()
        self.assertEqual(samples[0]["query"], "VLAN 不通")
        self.assertEqual(samples[0]["references"], ["VLAN-01"])

    def test_api_client_key_is_hashed_and_can_be_revoked(self) -> None:
        record, secret = self.store.create_api_client(
            "自动化平台",
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=1,
            now=2_000,
        )
        client_id = str(record["client_id"])
        self.assertEqual(record["display_name"], "自动化平台")
        self.assertNotIn(secret, repr(record))
        self.assertNotIn("key_hash", record)
        connection = sqlite3.connect(self.path)
        try:
            stored = connection.execute(
                "SELECT key_hash FROM api_clients WHERE client_id = ?",
                (client_id,),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(stored, self.store.api_key_digest(secret))
        self.assertNotIn(secret, stored)
        self.assertNotIn(secret.encode(), self.path.read_bytes())
        authenticated = self.store.authenticate_api_client(secret, now=2_001)
        assert authenticated is not None
        self.assertEqual(authenticated["client_id"], client_id)
        self.store.configure_api_client(
            client_id,
            enabled=False,
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=1,
            now=2_002,
        )
        self.assertIsNone(self.store.authenticate_api_client(secret, now=2_003))
        self.store.register_api_client(
            client_id,
            "rotated-environment-secret",
            requests_per_minute=999,
            requests_per_hour=999,
            max_concurrency=999,
            now=2_004,
        )
        self.assertIsNone(
            self.store.authenticate_api_client(
                "rotated-environment-secret", now=2_005
            ),
            "重启时重新登记环境密钥不能解除管理员的吊销状态",
        )
        records = self.store.api_client_records(now=2_006)
        self.assertFalse(records[0]["enabled"])
        self.assertEqual(records[0]["requests_per_minute"], 10)
        self.store.configure_api_client(
            client_id,
            enabled=True,
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=1,
            now=2_007,
        )
        self.assertIsNotNone(
            self.store.authenticate_api_client(
                "rotated-environment-secret", now=2_008
            )
        )
        self.assertIsNone(self.store.authenticate_api_client(secret, now=2_008))

    def test_api_request_minute_and_hour_limits_release_after_window(self) -> None:
        self.store.register_api_client(
            "minute-client",
            "minute-secret",
            requests_per_minute=2,
            requests_per_hour=10,
            max_concurrency=5,
            now=1_000,
        )
        first = self.store.reserve_api_request("minute-client", "diagnose", now=1_000)
        second = self.store.reserve_api_request("minute-client", "diagnose", now=1_001)
        self.assertTrue(first.allowed)
        self.assertEqual(first.minute_remaining, 1)
        self.assertTrue(second.allowed)
        self.store.finish_api_request(first.event_id, success=True, now=1_002)
        self.store.finish_api_request(second.event_id, success=True, now=1_003)
        blocked = self.store.reserve_api_request("minute-client", "diagnose", now=1_004)
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "minute_limit")
        self.assertGreaterEqual(blocked.retry_after, 56)
        self.assertLessEqual(blocked.retry_after, 60)
        allowed = self.store.reserve_api_request("minute-client", "diagnose", now=1_063)
        self.assertTrue(allowed.allowed)

        self.store.configure_api_client(
            "minute-client",
            enabled=True,
            requests_per_minute=100,
            requests_per_hour=2,
            max_concurrency=5,
            now=10_000,
        )
        hour_one = self.store.reserve_api_request(
            "minute-client", "diagnose", now=10_000
        )
        hour_two = self.store.reserve_api_request(
            "minute-client", "diagnose", now=10_001
        )
        self.assertTrue(hour_one.allowed and hour_two.allowed)
        self.store.finish_api_request(hour_one.event_id, success=True, now=10_002)
        self.store.finish_api_request(hour_two.event_id, success=True, now=10_003)
        hour_blocked = self.store.reserve_api_request(
            "minute-client", "diagnose", now=10_004
        )
        self.assertFalse(hour_blocked.allowed)
        self.assertEqual(hour_blocked.reason, "hour_limit")
        hour_allowed = self.store.reserve_api_request(
            "minute-client", "diagnose", now=13_601
        )
        self.assertTrue(hour_allowed.allowed)

    def test_api_concurrency_lease_is_released_and_expires(self) -> None:
        self.store.register_api_client(
            "busy-client",
            "busy-secret",
            requests_per_minute=100,
            requests_per_hour=100,
            max_concurrency=1,
            now=1_000,
        )
        first = self.store.reserve_api_request(
            "busy-client", "assistant.query", lease_seconds=30, now=1_000
        )
        self.assertTrue(first.allowed)
        self.assertEqual(first.concurrency_remaining, 0)
        blocked = self.store.reserve_api_request(
            "busy-client", "assistant.query", lease_seconds=30, now=1_001
        )
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "concurrency_limit")
        self.store.finish_api_request(first.event_id, success=True, now=1_002)
        released = self.store.reserve_api_request(
            "busy-client", "assistant.query", lease_seconds=5, now=1_003
        )
        self.assertTrue(released.allowed)
        expired = self.store.reserve_api_request(
            "busy-client", "assistant.query", now=1_009
        )
        self.assertTrue(expired.allowed)
        records = self.store.api_client_records(now=1_010)
        self.assertEqual(records[0]["active"], 1)

    def test_api_client_aggregate_reports_each_client_independently(self) -> None:
        self.store.register_api_client(
            "client-one",
            "client-one-secret",
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=2,
            now=1_000,
        )
        self.store.register_api_client(
            "client-two",
            "client-two-secret",
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=2,
            now=1_000,
        )
        first = self.store.reserve_api_request(
            "client-one", "diagnose", now=1_001
        )
        second = self.store.reserve_api_request(
            "client-one", "knowledge.stats", now=1_002
        )
        self.assertTrue(first.allowed and second.allowed)
        records = {
            item["client_id"]: item
            for item in self.store.api_client_records(now=1_003)
        }
        self.assertEqual(records["client-one"]["minute_used"], 2)
        self.assertEqual(records["client-one"]["hour_used"], 2)
        self.assertEqual(records["client-one"]["active"], 2)
        self.assertEqual(records["client-two"]["minute_used"], 0)
        self.assertEqual(records["client-two"]["hour_used"], 0)
        self.assertEqual(records["client-two"]["active"], 0)
        self.store.finish_api_request(first.event_id, success=True, now=1_004)
        finished = {
            item["client_id"]: item
            for item in self.store.api_client_records(now=1_005)
        }
        self.assertEqual(finished["client-one"]["active"], 1)
        self.assertEqual(finished["client-one"]["minute_used"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
