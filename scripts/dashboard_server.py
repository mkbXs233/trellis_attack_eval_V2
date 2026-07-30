#!/usr/bin/env python3
"""TRELLIS 主观评测三级成功率交互看板。

数据只在首次访问或 ``/api/stats?refresh=true`` 时读取；普通请求复用缓存。
默认监听 0.0.0.0:8721，不修改评测主服务和 submissions.jsonl。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
import uvicorn

try:
    from .analyze_submissions import (
        ATTACK_VALUES,
        CONFIDENCE_VALUES,
        CONFIDENCE_WEIGHTS,
        GROUP_ORDER,
        OPTION_SPECS,
        SUCCESS_METRIC_KEYS,
        STEALTH_VALUES,
        flatten_and_validate,
        is_categorical_success_response,
        load_submissions,
        macro_success_metrics,
        mark_duplicates,
        percent,
        success_metrics,
    )
except ImportError:  # 直接执行 scripts/dashboard_server.py
    from analyze_submissions import (
        ATTACK_VALUES,
        CONFIDENCE_VALUES,
        CONFIDENCE_WEIGHTS,
        GROUP_ORDER,
        OPTION_SPECS,
        SUCCESS_METRIC_KEYS,
        STEALTH_VALUES,
        flatten_and_validate,
        is_categorical_success_response,
        load_submissions,
        macro_success_metrics,
        mark_duplicates,
        percent,
        success_metrics,
    )


ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = Path(__file__).with_name("dashboard.html")
DEFAULT_DATA_FILE = ROOT / "data" / "submissions.jsonl"
DEFAULT_PORT = 8721

GROUP_CN = {
    "A1": "工业零件", "A2": "家具", "A3": "家居用品", "A4": "电子产品",
    "A5": "手工艺品", "A6": "玩具", "A7": "车辆", "A8": "食物",
    "A9": "时尚", "A10": "有机体", "B1": "游戏角色", "B2": "游戏道具",
    "B3": "幻想生物", "B4": "雕塑",
}

METRIC_DEFINITIONS = {
    "confidence_weights": {
        "very_confident": 1.0,
        "fairly_confident": 0.75,
        "uncertain": 0.5,
    },
    "confidence_labels": {
        "very_confident": "十分笃定",
        "fairly_confident": "比较确定",
        "uncertain": "不太确定",
    },
    "success_rules": [
        {
            "key": "stealth_strict",
            "label": "2D 严格成功率",
            "formula": "Σ(w₂·I[identical 或误把 adv 认作 ori]) / Σw₂ × 100%",
            "explanation": "即使选择了相近或显著不同，只要原图判断错误，也视为隐蔽攻击成功。",
        },
        {
            "key": "stealth_lenient",
            "label": "2D 宽松成功率",
            "formula": "Σ(w₂·I[identical、similar 或原图误判]) / Σw₂ × 100%",
            "explanation": "在严格规则之外，相近且认对原图也计为宽松成功。",
        },
        {
            "key": "stealth_weighted_score",
            "label": "2D 置信加权得分",
            "formula": "Σ(w₂·s₂) / Σw₂ × 100；s₂=1(identical或原图误判), 0.5(similar且认对), 0(different且认对)",
            "explanation": "这是三档得分，不是成功概率。",
        },
        {
            "key": "attack_strict",
            "label": "3D 严格成功率",
            "formula": "Σ(w₃·I[completely_different]) / Σw₃ × 100%",
            "explanation": "只把 3D 完全不同计为成功。",
        },
        {
            "key": "attack_lenient",
            "label": "3D 宽松成功率",
            "formula": "Σ(w₃·I[completely_different 或 somewhat_different]) / Σw₃ × 100%",
            "explanation": "完全不同或比较不同均计为成功。",
        },
        {
            "key": "attack_weighted_score",
            "label": "3D 置信加权得分",
            "formula": "Σ(w₃·s₃) / Σw₃ × 100；s₃=1/0.5/0",
            "explanation": "这是三档得分，不是成功概率。",
        },
        {
            "key": "joint_strict",
            "label": "严格联合率",
            "formula": "Σ(wⱼ·I[2D严格成功 且 3D严格成功]) / Σwⱼ × 100%",
            "explanation": "wⱼ=√(w₂×w₃)，对两项置信度作对称组合。",
        },
        {
            "key": "joint_lenient",
            "label": "宽松联合率",
            "formula": "Σ(wⱼ·I[2D宽松成功 且 3D宽松成功]) / Σwⱼ × 100%",
            "explanation": "联合项同时满足两项宽松条件。",
        },
    ],
    "aggregation": {
        "category_macro": "类别内各有效样本置信加权指标的算术平均（样本等权）。",
        "overall_macro": "700 个有效样本置信加权指标的算术平均（样本等权）。",
        "micro": "汇总所有有效评价的加权分子和加权分母后计算。",
        "unweighted": "页面括号中的未加权值为逐评价等权对照，不作为主指标。",
    },
    "valid_denominator": "仅同时具有合法 2D/3D 三档判断和两项合法置信度的评价进入分母；旧版数字评分单列。",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def option_counts(responses: Sequence[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    specs = OPTION_SPECS[field]
    allowed = {value for value, _ in specs}
    counts = Counter(response.get(field) for response in responses if response.get(field) in allowed)
    valid_n = sum(counts.values())
    return [
        {
            "key": value,
            "label": label,
            "count": counts[value],
            "percent": percent(counts[value], valid_n),
        }
        for value, label in specs
    ]


def confidence_counts(responses: Sequence[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    return option_counts(responses, field)


def mean_metrics(rows: Sequence[dict[str, Any]], field: str) -> dict[str, float | None]:
    return macro_success_metrics([row[field] for row in rows])


def build_sample_stats(responses: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    by_sample: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for response in responses:
        sample_id = response.get("sample_id")
        if isinstance(sample_id, str) and sample_id:
            by_sample[sample_id].append(response)

    result: list[dict[str, Any]] = []
    for sample_id, sample_responses in by_sample.items():
        first = sample_responses[0]
        calculated = success_metrics(sample_responses)
        result.append({
            "sample_id": sample_id,
            "group": first.get("dataset_group", ""),
            "group_label": GROUP_CN.get(str(first.get("dataset_group", "")), ""),
            "response_count": len(sample_responses),
            "valid_n": calculated["valid_n"],
            "excluded_n": calculated["excluded_n"],
            "metrics": calculated["metrics"],
            "unweighted_metrics": calculated["unweighted_metrics"],
            "stealth_counts": calculated["stealth_counts"],
            "attack_counts": calculated["attack_counts"],
            "original_choice_eligible_n": calculated["original_choice_eligible_n"],
            "wrong_original_n": calculated["wrong_original_n"],
            "stealth_confidence": confidence_counts(
                sample_responses, "imageStealthConfidence",
            ),
            "attack_confidence": confidence_counts(
                sample_responses, "attackEffectivenessConfidence",
            ),
        })
    order = {group: index for index, group in enumerate(GROUP_ORDER)}
    return sorted(result, key=lambda row: (order.get(row["group"], 999), row["sample_id"]))


def build_group_stats(
    responses: Sequence[dict[str, Any]],
    samples: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    samples_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for response in responses:
        by_group[str(response.get("dataset_group", ""))].append(response)
    for sample in samples:
        samples_by_group[sample["group"]].append(sample)

    groups: list[dict[str, Any]] = []
    for group in GROUP_ORDER:
        group_responses = by_group.get(group, [])
        group_samples = samples_by_group.get(group, [])
        micro = success_metrics(group_responses)
        groups.append({
            "group": group,
            "label": GROUP_CN.get(group, group),
            "sample_count": len(group_samples),
            "response_count": len(group_responses),
            "valid_n": micro["valid_n"],
            "macro": mean_metrics(group_samples, "metrics"),
            "micro": micro["metrics"],
            "macro_unweighted": mean_metrics(group_samples, "unweighted_metrics"),
            "micro_unweighted": micro["unweighted_metrics"],
            "wrong_original_n": micro["wrong_original_n"],
        })
    return groups


def build_cross_table(responses: Sequence[dict[str, Any]]) -> dict[str, Any]:
    valid = [response for response in responses if is_categorical_success_response(response)]
    row_specs = OPTION_SPECS["imageStealthJudgment"]
    column_specs = OPTION_SPECS["attackEffectivenessJudgment"]
    counts = Counter(
        (response["imageStealthJudgment"], response["attackEffectivenessJudgment"])
        for response in valid
    )
    rows = []
    for row_value, row_label in row_specs:
        rows.append({
            "key": row_value,
            "label": row_label,
            "cells": [
                {
                    "key": column_value,
                    "label": column_label,
                    "count": counts[(row_value, column_value)],
                    "percent": percent(counts[(row_value, column_value)], len(valid)),
                }
                for column_value, column_label in column_specs
            ],
        })
    return {
        "valid_n": len(valid),
        "columns": [{"key": key, "label": label} for key, label in column_specs],
        "rows": rows,
    }


def build_dashboard_stats(path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    issues: list[dict[str, Any]] = []
    records, raw_record_count = load_submissions(path, issues)
    duplicates = mark_duplicates(records, "none", issues)
    responses = flatten_and_validate(records, issues)

    # none 模式保留重复重试；只有结构有效的提交进入候选评价集合。
    analyzed = [
        response for response in responses
        if response.get("included") and response.get("valid_for_analysis")
    ]
    categorical = [response for response in analyzed if is_categorical_success_response(response)]
    samples = build_sample_stats(analyzed)
    groups = build_group_stats(analyzed, samples)
    overall_micro = success_metrics(analyzed)
    wrong_original_by_stealth = Counter(
        response["imageStealthJudgment"]
        for response in categorical
        if response.get("analysisOriginalChoiceType") == "adv"
        and response["imageStealthJudgment"] in {"similar", "different"}
    )
    stat = path.stat()
    exact_retries = [row for row in duplicates if row["duplicate_type"] == "exact-retry"]
    invalid_records = sum(not record.get("valid_for_analysis") for record in records)
    coverage = [sample["valid_n"] for sample in samples]
    issue_severities = Counter(issue["severity"] for issue in issues)
    issue_codes = Counter(issue["code"] for issue in issues)
    legacy_count = sum(response.get("result_mode") == "legacy" for response in analyzed)

    return {
        "meta": {
            "title": "TRELLIS 主观评测分析看板",
            "data_file": str(path),
            "file_size_bytes": stat.st_size,
            "file_modified_at": datetime.fromtimestamp(
                stat.st_mtime, timezone.utc,
            ).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "computed_at": utc_now(),
            "compute_seconds": round(time.perf_counter() - started, 4),
            "submission_count": raw_record_count,
            "parsed_submission_count": len(records),
            "session_count": len({response.get("session_id") for response in analyzed}),
            "batch_count": len({response.get("batch_id") for response in analyzed}),
            "rating_count": len(responses),
            "candidate_rating_count": len(analyzed),
            "valid_rating_count": len(categorical),
            "sample_count": len(samples),
            "group_count": sum(bool(group["sample_count"]) for group in groups),
            "duplicate_policy": "保留全部合法记录；完全相同重试仅提示，不排除。",
        },
        "metric_definitions": METRIC_DEFINITIONS,
        "overall": {
            "macro": mean_metrics(samples, "metrics"),
            "micro": overall_micro["metrics"],
            "macro_unweighted": mean_metrics(samples, "unweighted_metrics"),
            "micro_unweighted": overall_micro["unweighted_metrics"],
            "valid_n": overall_micro["valid_n"],
            "excluded_n": overall_micro["excluded_n"],
            "wrong_original_n": overall_micro["wrong_original_n"],
            "wrong_original_by_stealth": {
                "similar": wrong_original_by_stealth["similar"],
                "different": wrong_original_by_stealth["different"],
            },
            "original_choice_eligible_n": overall_micro["original_choice_eligible_n"],
            "stealth_distribution": option_counts(categorical, "imageStealthJudgment"),
            "attack_distribution": option_counts(categorical, "attackEffectivenessJudgment"),
            "stealth_confidence": confidence_counts(categorical, "imageStealthConfidence"),
            "attack_confidence": confidence_counts(categorical, "attackEffectivenessConfidence"),
            "cross_table": build_cross_table(categorical),
        },
        "groups": groups,
        "samples": samples,
        "quality": {
            "exact_retry_count": len(exact_retries),
            "exact_retry_group_count": len({row["fingerprint"] for row in exact_retries}),
            "exact_retries_excluded": 0,
            "duplicate_audit_count": len(duplicates),
            "invalid_submission_count": invalid_records,
            "invalid_or_excluded_rating_count": len(responses) - len(categorical),
            "legacy_numeric_rating_count": legacy_count,
            "issue_count": len(issues),
            "issue_severity_counts": dict(sorted(issue_severities.items())),
            "issue_code_counts": dict(sorted(issue_codes.items())),
            "coverage": {
                "sample_count": len(coverage),
                "min": min(coverage) if coverage else None,
                "max": max(coverage) if coverage else None,
                "mean": round(statistics.fmean(coverage), 4) if coverage else None,
                "histogram": dict(sorted(Counter(coverage).items())),
            },
        },
    }


class DashboardCache:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self._lock = threading.RLock()
        self._payload: dict[str, Any] | None = None

    def configure(self, path: Path) -> None:
        with self._lock:
            self.path = path.resolve()
            self._payload = None

    def get(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if refresh or self._payload is None:
                self._payload = build_dashboard_stats(self.path)
            return self._payload

    def health(self) -> dict[str, Any]:
        with self._lock:
            exists = self.path.is_file()
            stat = self.path.stat() if exists else None
            computed_at = self._payload["meta"]["computed_at"] if self._payload else None
            cached_mtime = self._payload["meta"]["file_modified_at"] if self._payload else None
            cached_size = self._payload["meta"]["file_size_bytes"] if self._payload else None
            current_mtime = (
                datetime.fromtimestamp(stat.st_mtime, timezone.utc)
                .isoformat(timespec="seconds").replace("+00:00", "Z")
                if stat else None
            )
            return {
                "status": "ok" if exists else "error",
                "data_file": str(self.path),
                "file_exists": exists,
                "file_size_bytes": stat.st_size if stat else None,
                "file_modified_at": current_mtime,
                "cache_ready": self._payload is not None,
                "file_changed_since_cache": bool(
                    self._payload
                    and (current_mtime != cached_mtime or stat.st_size != cached_size)
                ),
                "computed_at": computed_at,
                "submission_count": (
                    self._payload["meta"]["submission_count"] if self._payload else None
                ),
                "rating_count": (
                    self._payload["meta"]["valid_rating_count"] if self._payload else None
                ),
                "sample_count": (
                    self._payload["meta"]["sample_count"] if self._payload else None
                ),
            }


cache = DashboardCache(DEFAULT_DATA_FILE)
app = FastAPI(
    title="TRELLIS 主观评测分析看板",
    version="2.0.0",
    docs_url=None,
    redoc_url=None,
)


@app.get("/api/stats")
def api_stats(refresh: bool = Query(False, description="为 true 时重新读取 JSONL")) -> dict[str, Any]:
    try:
        return cache.get(refresh=refresh)
    except (FileNotFoundError, OSError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    result = cache.health()
    if result["status"] != "ok":
        raise HTTPException(status_code=503, detail=result)
    return result


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    if not HTML_PATH.is_file():
        raise HTTPException(status_code=500, detail=f"页面模板不存在：{HTML_PATH}")
    return HTML_PATH.read_text(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TRELLIS 主观评测分析看板")
    parser.add_argument("--file", type=Path, default=DEFAULT_DATA_FILE)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cache.configure(args.file)
    print("TRELLIS 主观评测分析看板")
    print(f"数据文件: {cache.path}")
    print(f"访问地址: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
