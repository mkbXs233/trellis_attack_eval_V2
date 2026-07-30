#!/usr/bin/env python3
"""TRELLIS 主观评测看板公式、回归、缓存和 API 测试。"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

try:
    from .analyze_submissions import success_metrics
    from .dashboard_server import (
        DashboardCache,
        app,
        build_dashboard_stats,
        cache,
    )
except ImportError:
    from analyze_submissions import success_metrics
    from dashboard_server import DashboardCache, app, build_dashboard_stats, cache


ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "data" / "submissions.jsonl"


def response(
    stealth: str,
    attack: str,
    *,
    stealth_confidence: str = "very_confident",
    attack_confidence: str = "very_confident",
    original_type: str | None = None,
) -> dict[str, object]:
    return {
        "imageStealthJudgment": stealth,
        "imageStealthConfidence": stealth_confidence,
        "attackEffectivenessJudgment": attack,
        "attackEffectivenessConfidence": attack_confidence,
        "analysisOriginalChoiceType": original_type,
    }


class SuccessFormulaTests(unittest.TestCase):
    def test_wrong_original_is_full_2d_success_and_confidence_is_weight(self) -> None:
        rows = [
            response("identical", "completely_different"),
            response(
                "similar", "somewhat_different",
                stealth_confidence="fairly_confident",
                attack_confidence="fairly_confident",
                original_type="ori",
            ),
            response(
                "different", "completely_different",
                stealth_confidence="uncertain",
                attack_confidence="uncertain",
                original_type="adv",
            ),
            response("different", "no_obvious_difference", original_type="ori"),
        ]
        result = success_metrics(rows)

        self.assertEqual(result["valid_n"], 4)
        self.assertEqual(result["wrong_original_n"], 1)
        self.assertEqual(result["raw_numerators"]["stealth_strict"], 2)
        self.assertEqual(result["unweighted_metrics"]["stealth_strict"], 50.0)
        self.assertEqual(result["metrics"]["stealth_strict"], 46.1538)
        self.assertEqual(result["metrics"]["stealth_lenient"], 69.2308)
        self.assertEqual(result["metrics"]["stealth_weighted_score"], 57.6923)
        self.assertEqual(result["metrics"]["attack_strict"], 46.1538)
        self.assertEqual(result["metrics"]["attack_lenient"], 69.2308)
        self.assertEqual(result["metrics"]["joint_strict"], 46.1538)
        self.assertEqual(result["metrics"]["joint_lenient"], 69.2308)

    def test_joint_uses_geometric_mean_and_invalid_confidence_is_excluded(self) -> None:
        rows = [
            response(
                "identical", "completely_different",
                stealth_confidence="very_confident",
                attack_confidence="uncertain",
            ),
            response(
                "different", "no_obvious_difference",
                stealth_confidence="uncertain",
                attack_confidence="very_confident",
                original_type="ori",
            ),
            response(
                "identical", "completely_different",
                stealth_confidence="invalid",
            ),
        ]
        result = success_metrics(rows)
        self.assertEqual(result["valid_n"], 2)
        self.assertEqual(result["excluded_n"], 1)
        self.assertAlmostEqual(
            result["weighted_denominators"]["joint_strict"],
            2 * (0.5 ** 0.5),
            places=5,
        )
        self.assertEqual(result["metrics"]["joint_strict"], 50.0)


class CurrentFileRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.payload = build_dashboard_stats(DATA_FILE)

    def test_current_shape_and_quality(self) -> None:
        meta = self.payload["meta"]
        self.assertEqual(meta["submission_count"], 417)
        self.assertEqual(meta["rating_count"], 5838)
        self.assertEqual(meta["valid_rating_count"], 5838)
        self.assertEqual(meta["sample_count"], 700)
        self.assertEqual(meta["group_count"], 14)
        self.assertEqual(self.payload["quality"]["exact_retry_count"], 8)
        self.assertEqual(self.payload["quality"]["exact_retries_excluded"], 0)
        self.assertEqual(self.payload["quality"]["invalid_submission_count"], 0)
        self.assertEqual(self.payload["overall"]["wrong_original_n"], 324)
        self.assertEqual(
            self.payload["overall"]["wrong_original_by_stealth"],
            {"similar": 316, "different": 8},
        )

    def test_current_weighted_macro_baseline(self) -> None:
        expected = {
            "stealth_strict": 76.4216,
            "stealth_lenient": 97.7350,
            "stealth_weighted_score": 87.0783,
            "attack_strict": 80.6258,
            "attack_lenient": 99.2506,
            "attack_weighted_score": 89.9382,
            "joint_strict": 59.0695,
            "joint_lenient": 96.8911,
        }
        self.assertEqual(self.payload["overall"]["macro"], expected)

    def test_groups_and_samples_recompute_consistently(self) -> None:
        groups = self.payload["groups"]
        samples = self.payload["samples"]
        self.assertEqual(len(groups), 14)
        self.assertEqual(len(samples), 700)
        self.assertTrue(all(group["sample_count"] == 50 for group in groups))
        self.assertTrue(all(group["response_count"] == 417 for group in groups))
        self.assertEqual(sum(sample["response_count"] for sample in samples), 5838)
        self.assertEqual(min(sample["valid_n"] for sample in samples), 4)
        self.assertEqual(max(sample["valid_n"] for sample in samples), 13)
        self.assertTrue(all(
            0 <= value <= 100
            for sample in samples
            for value in sample["metrics"].values()
            if value is not None
        ))


class CacheAndApiTests(unittest.TestCase):
    def test_normal_request_uses_cache_until_explicit_refresh(self) -> None:
        with DATA_FILE.open(encoding="utf-8") as handle:
            first_record = handle.readline()
        original = json.loads(first_record)
        second = json.loads(first_record)
        second["evaluationId"] = f"{original['evaluationId']}-cache-test"
        second["sessionId"] = f"{original['sessionId']}-cache-test"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "submissions.jsonl"
            path.write_text(first_record, encoding="utf-8")
            local_cache = DashboardCache(path)
            self.assertEqual(local_cache.get()["meta"]["submission_count"], 1)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(second, ensure_ascii=False) + "\n")
            self.assertEqual(local_cache.get()["meta"]["submission_count"], 1)
            self.assertTrue(local_cache.health()["file_changed_since_cache"])
            self.assertEqual(local_cache.get(refresh=True)["meta"]["submission_count"], 2)

    def test_root_stats_and_health(self) -> None:
        previous_path = cache.path
        try:
            cache.configure(DATA_FILE)
            client = TestClient(app)
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("TRELLIS 主观评测分析看板", page.text)
            stats = client.get("/api/stats")
            self.assertEqual(stats.status_code, 200)
            self.assertEqual(stats.json()["meta"]["sample_count"], 700)
            health = client.get("/api/health")
            self.assertEqual(health.status_code, 200)
            self.assertTrue(health.json()["cache_ready"])
        finally:
            cache.configure(previous_path)

    def test_page_is_dark_manual_refresh_ui_with_unique_ids(self) -> None:
        html = (ROOT / "scripts" / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn("color-scheme: dark", html)
        self.assertIn("--bg: #070b14", html)
        self.assertIn("手动刷新数据", html)
        self.assertNotIn("setInterval(", html)
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
