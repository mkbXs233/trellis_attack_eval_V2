#!/usr/bin/env python3
"""原始选项分布、Excel 与网站 API 回归测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

try:
    from .direct_option_analysis import DEFAULT_INPUT, build_direct_stats, export_reports
    from .direct_option_dashboard import HTML_PATH, app, cache
except ImportError:
    from direct_option_analysis import DEFAULT_INPUT, build_direct_stats, export_reports
    from direct_option_dashboard import HTML_PATH, app, cache


FORBIDDEN_OUTPUT_TERMS = ("成功率", "成功数", "失败", "误判", "计入成功")


def make_item(
    sample_id: str,
    stealth: str,
    stealth_confidence: str,
    attack: str,
    attack_confidence: str,
    *,
    choice: str | None = None,
    image_a: str = "ori",
) -> dict[str, object]:
    image_b = "adv" if image_a == "ori" else "ori"
    selected_type = image_a if choice == "imageA" else image_b if choice == "imageB" else None
    return {
        "order": 1,
        "datasetGroup": "A1",
        "sampleId": sample_id,
        "imageAType": image_a,
        "imageBType": image_b,
        "oriImagePath": "ori.png",
        "advImagePath": "adv.png",
        "gtModelPath": "gt.glb",
        "reconOriModelPath": "ori.glb",
        "reconAdvModelPath": "adv.glb",
        "result": {
            "imageStealthJudgment": stealth,
            "imageStealthConfidence": stealth_confidence,
            "subjectiveOriginalChoice": choice,
            "subjectiveOriginalChoiceType": selected_type,
            "attackEffectivenessJudgment": attack,
            "attackEffectivenessConfidence": attack_confidence,
            "comment": "",
        },
    }


def dimension_counts(aggregate: dict[str, object], key: str) -> dict[str, int]:
    return {
        row["option"]: row["count"]
        for row in aggregate["distributions"]
        if row["dimension"] == key
    }


def conditional_counts(
    aggregate: dict[str, object], kind: str, parent_option: str,
) -> dict[str, int]:
    return {
        row["confidence_option"]: row["count"]
        for row in aggregate["confidence_by_judgment"][kind]
        if row["parent_option"] == parent_option
    }


class RuleTests(unittest.TestCase):
    def test_counts_only_raw_fields_and_uses_explicit_denominators(self) -> None:
        submission = {
            "evaluationId": "eval-test",
            "sessionId": "session-test",
            "batchId": "batch-test",
            "startedAt": "2026-01-01T00:00:00Z",
            "submittedAt": "2026-01-01T00:01:00Z",
            "items": [
                make_item("A1_1", "identical", "very_confident", "completely_different", "very_confident"),
                make_item("A1_2", "similar", "fairly_confident", "somewhat_different", "fairly_confident", choice="imageA"),
                make_item("A1_3", "different", "uncertain", "no_obvious_difference", "uncertain", choice="imageB"),
                make_item("A1_4", "different", "very_confident", "no_obvious_difference", "very_confident", choice="imageA"),
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "submissions.jsonl"
            path.write_text(json.dumps(submission, ensure_ascii=False) + "\n", encoding="utf-8")
            overall = build_direct_stats(path)["overall"]
        self.assertEqual(dimension_counts(overall, "stealth_judgment"), {
            "identical": 1, "similar": 1, "different": 2,
        })
        self.assertEqual(dimension_counts(overall, "stealth_effect_detail"), {
            "identical": 1, "similar_ori": 1, "similar_adv": 0,
            "different_ori": 1, "different_adv": 1,
        })
        self.assertEqual(conditional_counts(overall, "stealth", "different"), {
            "very_confident": 1, "fairly_confident": 0, "uncertain": 1,
        })
        self.assertEqual(conditional_counts(overall, "attack", "no_obvious_difference"), {
            "very_confident": 1, "fairly_confident": 0, "uncertain": 1,
        })
        self.assertEqual(dimension_counts(overall, "original_slot"), {"imageA": 2, "imageB": 1})
        original_rows = [
            row for row in overall["distributions"] if row["dimension"] == "original_slot"
        ]
        self.assertTrue(all(row["denominator"] == 3 for row in original_rows))
        self.assertEqual(sum(row["count"] for row in overall["cross_2d_3d"]), 4)


class CurrentDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.stats = build_direct_stats(DEFAULT_INPUT)

    def test_shape_and_overall_baselines(self) -> None:
        meta = self.stats["meta"]
        self.assertEqual(meta["submission_count"], 417)
        self.assertEqual(meta["response_count"], 5838)
        self.assertEqual(meta["group_count"], 14)
        self.assertEqual(meta["sample_count"], 700)
        overall = self.stats["overall"]
        self.assertEqual(dimension_counts(overall, "stealth_judgment"), {
            "identical": 4083, "similar": 1605, "different": 150,
        })
        self.assertEqual(dimension_counts(overall, "stealth_effect_detail"), {
            "identical": 4083,
            "similar_ori": 1289,
            "similar_adv": 316,
            "different_ori": 142,
            "different_adv": 8,
        })
        self.assertEqual(dimension_counts(overall, "original_slot"), {"imageA": 925, "imageB": 830})
        self.assertEqual(dimension_counts(overall, "original_type"), {"ori": 1431, "adv": 324})
        self.assertEqual(dimension_counts(overall, "attack_judgment"), {
            "completely_different": 4688,
            "somewhat_different": 1103,
            "no_obvious_difference": 47,
        })
        self.assertEqual(conditional_counts(overall, "stealth", "identical"), {
            "very_confident": 2899, "fairly_confident": 1182, "uncertain": 2,
        })
        self.assertEqual(conditional_counts(overall, "stealth", "similar"), {
            "very_confident": 885, "fairly_confident": 545, "uncertain": 175,
        })
        self.assertEqual(conditional_counts(overall, "stealth", "different"), {
            "very_confident": 38, "fairly_confident": 103, "uncertain": 9,
        })
        self.assertEqual(conditional_counts(overall, "attack", "completely_different"), {
            "very_confident": 4062, "fairly_confident": 626, "uncertain": 0,
        })
        self.assertEqual(conditional_counts(overall, "attack", "somewhat_different"), {
            "very_confident": 801, "fairly_confident": 287, "uncertain": 15,
        })
        self.assertEqual(conditional_counts(overall, "attack", "no_obvious_difference"), {
            "very_confident": 13, "fairly_confident": 33, "uncertain": 1,
        })

    def test_every_level_has_consistent_denominators(self) -> None:
        aggregates = [self.stats["overall"], *self.stats["groups"], *self.stats["samples"]]
        for aggregate in aggregates:
            by_dimension: dict[str, list[dict[str, object]]] = {}
            for row in aggregate["distributions"]:
                by_dimension.setdefault(row["dimension"], []).append(row)
            for rows in by_dimension.values():
                self.assertEqual(sum(row["count"] for row in rows), rows[0]["denominator"])
                self.assertTrue(all(row["denominator"] == rows[0]["denominator"] for row in rows))
            parent_counts = {
                "stealth": dimension_counts(aggregate, "stealth_judgment"),
                "attack": dimension_counts(aggregate, "attack_judgment"),
            }
            for kind in ("stealth", "attack"):
                conditional: dict[str, list[dict[str, object]]] = {}
                for row in aggregate["confidence_by_judgment"][kind]:
                    conditional.setdefault(row["parent_option"], []).append(row)
                for parent_option, rows in conditional.items():
                    self.assertEqual(sum(row["count"] for row in rows), parent_counts[kind][parent_option])
                    self.assertTrue(all(row["denominator"] == parent_counts[kind][parent_option] for row in rows))
            self.assertEqual(
                sum(row["count"] for row in aggregate["stealth_effect_detail"]),
                aggregate["response_count"],
            )
            self.assertEqual(sum(row["count"] for row in aggregate["cross_2d_3d"]), aggregate["response_count"])
            self.assertTrue(all(row["denominator"] == aggregate["response_count"] for row in aggregate["cross_2d_3d"]))

    def test_group_and_sample_rollups_cover_all_rows(self) -> None:
        self.assertEqual(len(self.stats["groups"]), 14)
        self.assertEqual(len(self.stats["samples"]), 700)
        self.assertTrue(all(group["sample_count"] == 50 for group in self.stats["groups"]))
        self.assertTrue(all(group["response_count"] == 417 for group in self.stats["groups"]))
        self.assertEqual(sum(group["response_count"] for group in self.stats["groups"]), 5838)
        self.assertEqual(sum(sample["response_count"] for sample in self.stats["samples"]), 5838)

    def test_export_has_eight_worksheets_and_no_derived_terms(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _, xlsx_path, markdown_path = export_reports(DEFAULT_INPUT, Path(directory))
            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("总体原始选项分布", markdown)
            for term in FORBIDDEN_OUTPUT_TERMS:
                self.assertNotIn(term, markdown)
            with zipfile.ZipFile(xlsx_path) as archive:
                workbook = archive.read("xl/workbook.xml").decode("utf-8")
                self.assertEqual(workbook.count("<sheet "), 8)
                self.assertIn("700样本2D×3D交叉", workbook)
                searchable = "\n".join(
                    archive.read(name).decode("utf-8")
                    for name in archive.namelist()
                    if name.endswith(".xml")
                )
                for term in FORBIDDEN_OUTPUT_TERMS:
                    self.assertNotIn(term, searchable)
                self.assertIn("父选项代码", searchable)
                self.assertIn("stealth_confidence_by_judgment", searchable)


class ApiTests(unittest.TestCase):
    def test_stats_health_page_and_downloads(self) -> None:
        previous_path = cache.path
        previous_output = cache.output_dir
        try:
            with tempfile.TemporaryDirectory() as directory:
                cache.configure(DEFAULT_INPUT, Path(directory))
                client = TestClient(app)
                page = client.get("/")
                self.assertEqual(page.status_code, 200)
                self.assertIn("原始选项分布看板", page.text)
                stats = client.get("/api/stats")
                self.assertEqual(stats.status_code, 200)
                payload = stats.json()
                self.assertNotIn("rows", payload)
                self.assertEqual(len(payload["dimensions"]), 5)
                self.assertIn("stealth_effect_detail", payload["overall"])
                self.assertIn("confidence_by_judgment", payload["overall"])
                self.assertEqual(len(payload["groups"]), 14)
                self.assertEqual(len(payload["samples"]), 700)
                encoded = json.dumps(payload, ensure_ascii=False)
                for term in FORBIDDEN_OUTPUT_TERMS:
                    self.assertNotIn(term, encoded)
                    self.assertNotIn(term, page.text)
                self.assertTrue(client.get("/api/health").json()["ok"])
                self.assertGreater(len(client.get("/download/excel").content), 1000)
                self.assertIn("总体原始选项分布", client.get("/download/markdown").text)
        finally:
            cache.configure(previous_path, previous_output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
