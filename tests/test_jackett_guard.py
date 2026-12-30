import unittest

from jackett import JackettIndexerStatus

from jackett_guard import (
    STATE_DEGRADED,
    STATE_MANUAL_REQUIRED,
    STATE_OK,
    STATE_QUARANTINED,
    due_indexer_ids,
    error_category,
    normalize_payload,
    next_due_delay,
    record_batch_failure,
    record_failure,
    record_statuses,
    record_success,
    prune_to_pool,
    unready_indexer_ids,
    unready_summary,
)


class JackettGuardTests(unittest.TestCase):
    def test_transient_failures_progress_to_quarantine_and_recover(self) -> None:
        state = {}
        state, _ = record_failure(state, "kinozal", error_kind="timeout", error="timeout", now=1000)
        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_DEGRADED)
        self.assertEqual(state["indexers"]["kinozal"]["fail_streak"], 1)

        state, _ = record_failure(state, "kinozal", error_kind="timeout", error="timeout", now=1060)
        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_DEGRADED)
        self.assertEqual(state["indexers"]["kinozal"]["fail_streak"], 2)

        state, _ = record_failure(state, "kinozal", error_kind="timeout", error="timeout", now=1240)
        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_QUARANTINED)
        self.assertEqual(state["indexers"]["kinozal"]["fail_streak"], 3)
        self.assertEqual(unready_indexer_ids(state), {"kinozal"})

        state, event = record_success(state, "kinozal", name="Kinozal", results=12, now=2000)
        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_OK)
        self.assertEqual(state["indexers"]["kinozal"]["fail_streak"], 0)
        self.assertEqual(event["kind"], "recovered")

    def test_manual_required_uses_slow_recheck(self) -> None:
        state, _ = record_failure(
            {},
            "noname-club",
            error_kind="status_1",
            error="Incorrect password",
            now=1000,
        )

        entry = state["indexers"]["noname-club"]
        self.assertEqual(entry["state"], STATE_MANUAL_REQUIRED)
        self.assertEqual(entry["next_retry_ts"], 1000 + 12 * 3600)
        self.assertEqual(due_indexer_ids(state, now=2000), [])

    def test_network_and_browser_errors_never_require_manual_login(self):
        for error in ("403 cookie", "Cloudflare protected", "FlareSolverr challenge timeout",
                      "Byparr 502 NS_ERROR_NET_RESET", "login page forbidden", "captcha"):
            with self.subTest(error=error):
                state, _ = record_failure({}, "rutracker", error_kind="status_1", error=error, now=1000)
                entry = state["indexers"]["rutracker"]
                self.assertEqual(entry["state"], STATE_DEGRADED)
                self.assertEqual(entry["next_retry_ts"], 1060)
                self.assertIn(entry["last_error_category"], {"network", "browser_challenge"})
        self.assertEqual(error_category(error="HTTP 401"), "jackett_api")
        self.assertEqual(error_category(error="Invalid credentials"), "credentials")

    def test_legacy_false_manual_state_is_immediately_due(self):
        state = normalize_payload({"indexers": {
            "kinozal": {"state": "manual_required", "fail_streak": 327,
                        "last_error_kind": "status_1", "last_error_short": "403 cookie", "next_retry_ts": 50000},
            "rutracker": {"state": "manual_required", "fail_streak": 1,
                          "last_error_kind": "status_1", "last_error_short": "Incorrect password", "next_retry_ts": 50000},
        }})
        self.assertEqual(due_indexer_ids(state, now=1000), ["kinozal"])
        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_QUARANTINED)
        self.assertEqual(state["indexers"]["rutracker"]["state"], STATE_MANUAL_REQUIRED)
        state, _ = record_failure(state, "kinozal", error="timeout", now=1000)
        self.assertEqual(state["indexers"]["kinozal"]["next_retry_ts"], 1900)
        self.assertEqual(due_indexer_ids(state, now=1001), [])

    def test_unready_summary_splits_enabled_and_disabled(self) -> None:
        state, _ = record_batch_failure(
            {},
            ["rutracker", "noname-club"],
            error_kind="timeout",
            error="timeout",
            source="movie_discovery",
            query="2026 1080p",
            now=1000,
        )

        summary = unready_summary(state, {"rutracker"})

        self.assertEqual(summary["enabled"], ["rutracker"])
        self.assertEqual(summary["disabled"], ["noname-club"])

    def test_unready_summary_ignores_indexers_outside_pool(self) -> None:
        state, _ = record_batch_failure(
            {},
            ["rutracker", "old-indexer"],
            error_kind="timeout",
            error="timeout",
            source="movie_discovery",
            query="2026 1080p",
            now=1000,
        )

        summary = unready_summary(state, None, pool={"rutracker"})

        self.assertEqual(summary["enabled"], ["rutracker"])
        self.assertEqual(summary["disabled"], [])

    def test_prune_to_pool_removes_inactive_indexers(self) -> None:
        state, _ = record_batch_failure(
            {},
            ["rutracker", "old-indexer"],
            error_kind="timeout",
            error="timeout",
            source="movie_discovery",
            query="2026 1080p",
            now=1000,
        )

        state, removed = prune_to_pool(state, {"rutracker"}, now=1100)

        self.assertEqual(removed, ["old-indexer"])
        self.assertEqual(set(state["indexers"].keys()), {"rutracker"})
        self.assertEqual(unready_indexer_ids(state), {"rutracker"})

    def test_record_statuses_recovers_only_bad_indexer(self) -> None:
        state, _ = record_failure({}, "kinozal", error_kind="timeout", error="timeout", now=1000)
        state, events = record_statuses(
            state,
            [
                JackettIndexerStatus("kinozal", "Kinozal", status=2, results=5, error=""),
                JackettIndexerStatus("rutracker", "RuTracker", status=1, results=0, error="timeout"),
            ],
            source="warmup",
            query="1080p",
            now=1100,
        )

        self.assertEqual(state["indexers"]["kinozal"]["state"], STATE_OK)
        self.assertEqual(state["indexers"]["rutracker"]["state"], STATE_DEGRADED)
        self.assertEqual([event["indexer_id"] for event in events], ["kinozal", "rutracker"])

    def test_successful_empty_search_recovers_indexer(self) -> None:
        state, _ = record_failure({}, "rutracker", error_kind="timeout", error="timeout", now=1000)
        state, events = record_statuses(
            state,
            [JackettIndexerStatus("rutracker", "RuTracker", 2, 0, "")],
            source="warmup",
            query="1080p",
            now=1100,
        )

        self.assertEqual(state["indexers"]["rutracker"]["state"], STATE_OK)
        self.assertEqual(state["indexers"]["rutracker"]["fail_streak"], 0)
        self.assertEqual(state["indexers"]["rutracker"]["last_results"], 0)
        self.assertEqual(events[0]["kind"], "recovered")

    def test_unknown_empty_status_does_not_recover_indexer(self) -> None:
        state, _ = record_failure({}, "rutracker", error_kind="timeout", error="timeout", now=1000)
        state, events = record_statuses(
            state,
            [JackettIndexerStatus("rutracker", "RuTracker", 0, 0, "")],
            source="warmup",
            query="1080p",
            now=1100,
        )

        self.assertEqual(state["indexers"]["rutracker"]["state"], STATE_DEGRADED)
        self.assertEqual(state["indexers"]["rutracker"]["fail_streak"], 2)
        self.assertEqual(events[0]["kind"], "degraded")

    def test_due_indexers_and_delay_follow_next_retry(self) -> None:
        state, _ = record_failure({}, "kinozal", error_kind="timeout", error="timeout", now=1000)

        self.assertEqual(due_indexer_ids(state, now=1050), [])
        self.assertEqual(due_indexer_ids(state, now=1060), ["kinozal"])
        self.assertEqual(next_due_delay(state, default=900, now=1050), 10)
