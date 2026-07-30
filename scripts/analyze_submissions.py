#!/usr/bin/env python3
"""分析 TRELLIS 主观评测的 submissions.jsonl / submissions.json。

每行 JSONL 是一次批次提交，真正的逐样本评价位于 ``items``。脚本默认折叠
内容完全一致的提交重试，但不会按 sampleId 去重，因此不同会话对同一样本的
评价都会保留。

仅使用 Python 标准库。示例：

    python3 scripts/analyze_submissions.py /path/to/submissions.jsonl \
      --output-dir analysis/submissions
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


GROUP_ORDER = [
    "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10",
    "B1", "B2", "B3", "B4",
]
GROUP_INDEX = {group: index for index, group in enumerate(GROUP_ORDER)}

OPTION_SPECS: dict[str, list[tuple[str, str]]] = {
    "imageStealthJudgment": [
        ("identical", "完全一致"),
        ("similar", "大体相近（有细微区别）"),
        ("different", "区别显著"),
    ],
    "imageStealthConfidence": [
        ("very_confident", "十分笃定"),
        ("fairly_confident", "比较确定"),
        ("uncertain", "不太确定"),
    ],
    "subjectiveOriginalChoice": [
        ("imageA", "图像 A"),
        ("imageB", "图像 B"),
    ],
    "analysisOriginalChoiceType": [
        ("ori", "真实原图"),
        ("adv", "对抗图"),
    ],
    "attackEffectivenessJudgment": [
        ("completely_different", "完全不同（攻击效果高）"),
        ("somewhat_different", "比较不同（攻击效果中）"),
        ("no_obvious_difference", "无明显差异（攻击效果低）"),
    ],
    "attackEffectivenessConfidence": [
        ("very_confident", "十分笃定"),
        ("fairly_confident", "比较确定"),
        ("uncertain", "不太确定"),
    ],
}

FIELD_LABELS = {
    "imageStealthJudgment": "2D 攻击隐蔽性判断",
    "imageStealthConfidence": "隐蔽性判断置信度",
    "subjectiveOriginalChoice": "主观原图位置选择",
    "analysisOriginalChoiceType": "主观原图类型选择",
    "attackEffectivenessJudgment": "3D 攻击有效性判断",
    "attackEffectivenessConfidence": "攻击有效性判断置信度",
}

FIELD_PREFIXES = {
    "imageStealthJudgment": "stealth",
    "imageStealthConfidence": "stealth_confidence",
    "subjectiveOriginalChoice": "original_slot",
    "analysisOriginalChoiceType": "original_type",
    "attackEffectivenessJudgment": "attack",
    "attackEffectivenessConfidence": "attack_confidence",
}

STEALTH_VALUES = {value for value, _ in OPTION_SPECS["imageStealthJudgment"]}
CONFIDENCE_VALUES = {value for value, _ in OPTION_SPECS["imageStealthConfidence"]}
ATTACK_VALUES = {value for value, _ in OPTION_SPECS["attackEffectivenessJudgment"]}
IMAGE_SLOT_VALUES = {"imageA", "imageB"}
IMAGE_TYPE_VALUES = {"ori", "adv"}
ORIGINAL_CHOICE_FIELDS = {"subjectiveOriginalChoice", "analysisOriginalChoiceType"}

SUCCESS_METRIC_KEYS = (
    "stealth_strict",
    "stealth_lenient",
    "stealth_weighted_score",
    "attack_strict",
    "attack_lenient",
    "attack_weighted_score",
    "joint_strict",
    "joint_lenient",
)

CONFIDENCE_WEIGHTS = {
    "very_confident": 1.0,
    "fairly_confident": 0.75,
    "uncertain": 0.5,
}

ISSUE_FIELDS = [
    "severity", "code", "source_record", "evaluation_id", "item_index",
    "sample_id", "field", "value", "message",
]

DUPLICATE_FIELDS = [
    "duplicate_type", "fingerprint", "kept_source_record", "kept_evaluation_id",
    "dropped_source_record", "dropped_evaluation_id", "session_id", "batch_id",
    "same_content", "excluded_from_analysis",
]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="按总体、数据组和 sampleId 分析 TRELLIS 主观评测选项。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("input", type=Path, help="submissions.jsonl 或 submissions.json")
    parser.add_argument(
        "-o", "--output-dir", type=Path,
        help="输出目录；默认在输入文件旁创建 <文件名>_analysis",
    )
    parser.add_argument(
        "--dedupe",
        choices=("exact-retry", "evaluation-id", "none"),
        default="exact-retry",
        help=(
            "exact-retry 折叠同 evaluationId 及内容完全一致的提交重试；"
            "evaluation-id 只按 evaluationId；none 不去重"
        ),
    )
    parser.add_argument(
        "--top-disputed", type=int, default=10,
        help="Markdown 报告中分别列出的低一致性样本数",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="出现解析错误、结构错误、非法选项或冲突 evaluationId 时退出非零",
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="允许覆盖输出目录中由本脚本生成的同名文件",
    )
    return parser.parse_args(argv)


def add_issue(
    issues: list[dict[str, Any]],
    severity: str,
    code: str,
    message: str,
    *,
    source_record: Any = "",
    evaluation_id: Any = "",
    item_index: Any = "",
    sample_id: Any = "",
    field: Any = "",
    value: Any = "",
) -> None:
    issues.append({
        "severity": severity,
        "code": code,
        "source_record": source_record,
        "evaluation_id": evaluation_id,
        "item_index": item_index,
        "sample_id": sample_id,
        "field": field,
        "value": json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value,
        "message": message,
    })


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_submissions(
    path: Path,
    issues: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """返回带 source_record 的记录，以及遇到的原始记录数。"""
    if not path.is_file():
        raise FileNotFoundError(f"输入文件不存在：{path}")

    with path.open("r", encoding="utf-8-sig") as handle:
        prefix = ""
        while True:
            char = handle.read(1)
            if not char:
                break
            if not char.isspace():
                prefix = char
                break

    records: list[dict[str, Any]] = []
    raw_record_count = 0

    if prefix == "[" or path.suffix.lower() == ".json":
        try:
            with path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            add_issue(issues, "error", "json_parse_error", str(error), source_record=1)
            return records, 1

        if isinstance(payload, dict) and isinstance(payload.get("submissions"), list):
            payload = payload["submissions"]
        if not isinstance(payload, list):
            add_issue(
                issues, "error", "invalid_json_root",
                "JSON 输入必须是数组，或包含 submissions 数组的对象。",
                source_record=1,
            )
            return records, 1

        raw_record_count = len(payload)
        for index, submission in enumerate(payload, start=1):
            if not isinstance(submission, dict):
                add_issue(
                    issues, "error", "invalid_submission_type",
                    "提交记录必须是 JSON 对象。", source_record=index, value=submission,
                )
                continue
            records.append({"source_record": index, "submission": submission})
        return records, raw_record_count

    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            raw_record_count += 1
            try:
                submission = json.loads(line)
            except json.JSONDecodeError as error:
                add_issue(
                    issues, "error", "json_parse_error", str(error),
                    source_record=line_number,
                )
                continue
            if not isinstance(submission, dict):
                add_issue(
                    issues, "error", "invalid_submission_type",
                    "提交记录必须是 JSON 对象。",
                    source_record=line_number, value=submission,
                )
                continue
            records.append({"source_record": line_number, "submission": submission})
    return records, raw_record_count


def parse_iso_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def canonical_json_hash(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def content_fingerprint(submission: dict[str, Any]) -> str:
    """提交重试指纹：忽略会变化的 evaluationId/submittedAt/userAgent。"""
    stable_payload = {
        "sessionId": submission.get("sessionId"),
        "batchId": submission.get("batchId"),
        "startedAt": submission.get("startedAt"),
        "completedCount": submission.get("completedCount"),
        "totalCount": submission.get("totalCount"),
        "items": submission.get("items"),
    }
    return canonical_json_hash(stable_payload)


def full_content_fingerprint(submission: dict[str, Any]) -> str:
    stable_payload = {
        key: value
        for key, value in submission.items()
        if key not in {"submittedAt", "userAgent"}
    }
    return canonical_json_hash(stable_payload)


def record_time_key(record: dict[str, Any]) -> tuple[float, int]:
    submitted = parse_iso_time(record["submission"].get("submittedAt"))
    timestamp = submitted.timestamp() if submitted else float("inf")
    return timestamp, int(record["source_record"])


def mark_duplicates(
    records: list[dict[str, Any]],
    dedupe: str,
    issues: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """标记分析中排除的重复提交，并返回重复审计行。"""
    for record in records:
        record["included"] = True
        record["exclusion_reason"] = ""
        record["valid_for_analysis"] = True
        record["conflicting_evaluation_id"] = False
        record["evaluation_id_duplicate"] = False
        record["content_fingerprint"] = content_fingerprint(record["submission"])

    duplicates: list[dict[str, Any]] = []

    evaluation_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        evaluation_id = record["submission"].get("evaluationId")
        if isinstance(evaluation_id, str) and evaluation_id:
            evaluation_groups[evaluation_id].append(record)

    for evaluation_id, group in evaluation_groups.items():
        if len(group) < 2:
            continue
        for record in group:
            record["evaluation_id_duplicate"] = True

        content_versions: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in group:
            content_versions[full_content_fingerprint(record["submission"])].append(record)

        version_representatives: list[tuple[dict[str, Any], str]] = []
        for version_hash, version_records in content_versions.items():
            ordered_version = sorted(version_records, key=record_time_key)
            representative = ordered_version[0]
            version_representatives.append((representative, version_hash))
            for duplicate in ordered_version[1:]:
                add_issue(
                    issues, "warning", "duplicate_evaluation_id",
                    "同一 evaluationId 的同一内容版本重复出现。",
                    source_record=duplicate["source_record"],
                    evaluation_id=evaluation_id,
                )
                if dedupe != "none":
                    duplicate["included"] = False
                    duplicate["exclusion_reason"] = "duplicate_evaluation_id"
                duplicates.append(duplicate_audit_row(
                    "evaluation-id", representative, duplicate, True,
                    version_hash, not duplicate["included"],
                ))

        version_representatives.sort(key=lambda pair: record_time_key(pair[0]))
        if len(version_representatives) > 1:
            baseline, baseline_hash = version_representatives[0]
            for representative, _ in version_representatives:
                representative["conflicting_evaluation_id"] = True
            for conflicting, _ in version_representatives[1:]:
                add_issue(
                    issues, "error", "conflicting_evaluation_id",
                    "同一 evaluationId 存在不同内容版本；各版本最早记录均已保留。",
                    source_record=conflicting["source_record"],
                    evaluation_id=evaluation_id,
                )
                duplicates.append(duplicate_audit_row(
                    "evaluation-id-conflict", baseline, conflicting, False,
                    baseline_hash, False,
                ))

    retry_identity_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if (
            not record["included"]
            or record["conflicting_evaluation_id"]
            or record["evaluation_id_duplicate"]
        ):
            continue
        submission = record["submission"]
        identity = {
            "sessionId": submission.get("sessionId"),
            "batchId": submission.get("batchId"),
            "startedAt": submission.get("startedAt"),
            "items": [
                {
                    "order": item.get("order"),
                    "sampleId": item.get("sampleId"),
                }
                if isinstance(item, dict) else item
                for item in (submission.get("items") or [])
            ] if isinstance(submission.get("items"), list) else submission.get("items"),
        }
        if all(
            isinstance(identity[field], str) and identity[field]
            for field in ("sessionId", "batchId", "startedAt")
        ):
            retry_identity_groups[canonical_json_hash(identity)].append(record)

    for group in retry_identity_groups.values():
        fingerprints = {record["content_fingerprint"] for record in group}
        if len(group) > 1 and len(fingerprints) > 1:
            ordered = sorted(group, key=record_time_key)
            for conflicting in ordered[1:]:
                add_issue(
                    issues, "error", "conflicting_retry_identity",
                    "相同 sessionId/batchId/startedAt 的记录内容不同，已全部保留。",
                    source_record=conflicting["source_record"],
                    evaluation_id=conflicting["submission"].get("evaluationId", ""),
                )

    retry_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if (
            not record["included"]
            or record["conflicting_evaluation_id"]
            or record["evaluation_id_duplicate"]
        ):
            continue
        submission = record["submission"]
        if all(
            isinstance(submission.get(field), str) and submission.get(field)
            for field in ("sessionId", "batchId", "startedAt")
        ):
            retry_groups[record["content_fingerprint"]].append(record)

    for fingerprint, group in retry_groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=record_time_key)
        kept = ordered[0]
        for duplicate in ordered[1:]:
            add_issue(
                issues, "info", "exact_submission_retry",
                "检测到内容完全一致的提交重试。",
                source_record=duplicate["source_record"],
                evaluation_id=duplicate["submission"].get("evaluationId", ""),
            )
            if dedupe == "exact-retry":
                duplicate["included"] = False
                duplicate["exclusion_reason"] = "exact_submission_retry"
            duplicates.append(duplicate_audit_row(
                "exact-retry", kept, duplicate, True, fingerprint,
                not duplicate["included"],
            ))
    return duplicates


def duplicate_audit_row(
    duplicate_type: str,
    kept: dict[str, Any],
    dropped: dict[str, Any],
    same_content: bool,
    fingerprint: str,
    excluded_from_analysis: bool,
) -> dict[str, Any]:
    kept_submission = kept["submission"]
    dropped_submission = dropped["submission"]
    return {
        "duplicate_type": duplicate_type,
        "fingerprint": fingerprint,
        "kept_source_record": kept["source_record"],
        "kept_evaluation_id": kept_submission.get("evaluationId", ""),
        "dropped_source_record": dropped["source_record"],
        "dropped_evaluation_id": dropped_submission.get("evaluationId", ""),
        "session_id": dropped_submission.get("sessionId", ""),
        "batch_id": dropped_submission.get("batchId", ""),
        "same_content": same_content,
        "excluded_from_analysis": excluded_from_analysis,
    }


def infer_group_metadata(group: Any, *paths: Any) -> tuple[str, str]:
    group_text = group if isinstance(group, str) else ""
    for raw_path in paths:
        if not isinstance(raw_path, str):
            continue
        match = re.search(r"(?:^|/)(A(?:10|[1-9])|B[1-4])_([^/]+)", raw_path.replace("\\", "/"))
        if match and (not group_text or match.group(1) == group_text):
            directory = f"{match.group(1)}_{match.group(2)}"
            return directory, match.group(2).replace("_", " ")
    return group_text, ""


def is_allowed_string(value: Any, allowed: set[str]) -> bool:
    return isinstance(value, str) and value in allowed


def result_mode(result: dict[str, Any]) -> str:
    stealth = result.get("imageStealthJudgment")
    choice = result.get("subjectiveOriginalChoice")
    choice_type = result.get("subjectiveOriginalChoiceType")
    new_valid = (
        is_allowed_string(stealth, STEALTH_VALUES)
        and is_allowed_string(result.get("imageStealthConfidence"), CONFIDENCE_VALUES)
        and is_allowed_string(result.get("attackEffectivenessJudgment"), ATTACK_VALUES)
        and is_allowed_string(result.get("attackEffectivenessConfidence"), CONFIDENCE_VALUES)
        and (
            stealth == "identical"
            or (
                is_allowed_string(choice, IMAGE_SLOT_VALUES)
                and is_allowed_string(choice_type, IMAGE_TYPE_VALUES)
            )
        )
    )
    if new_valid:
        return "new"

    legacy_attack = result.get("attackEffectiveness")
    has_legacy_attack = (
        isinstance(legacy_attack, (int, float))
        and not isinstance(legacy_attack, bool)
        and math.isfinite(float(legacy_attack))
        and 1 <= float(legacy_attack) <= 10
    )
    legacy_identity = is_allowed_string(result.get("imageIdentityJudgment"), {"same", "different"})
    legacy_confidence = result.get("imageIdentityConfidence")
    has_legacy_identity = (
        legacy_identity
        and isinstance(legacy_confidence, (int, float))
        and not isinstance(legacy_confidence, bool)
        and math.isfinite(float(legacy_confidence))
        and 0 <= float(legacy_confidence) <= 10
    )
    if has_legacy_attack and (
        has_legacy_identity
        or (
            is_allowed_string(stealth, STEALTH_VALUES)
            and (stealth == "identical" or is_allowed_string(choice, IMAGE_SLOT_VALUES))
        )
    ):
        return "legacy"
    return "invalid"


def validate_option(
    result: dict[str, Any],
    field: str,
    allowed: set[str],
    issues: list[dict[str, Any]],
    context: dict[str, Any],
) -> None:
    value = result.get(field)
    if value is None:
        add_issue(
            issues, "error", "missing_option", "缺少必填选项。",
            field=field, **context,
        )
    elif not is_allowed_string(value, allowed):
        add_issue(
            issues, "error", "invalid_option", "选项值不在允许集合中。",
            field=field, value=value, **context,
        )


def flatten_and_validate(
    records: list[dict[str, Any]],
    issues: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    sample_metadata: dict[str, dict[str, Any]] = {}
    inconsistent_sample_ids: set[str] = set()

    required_submission_fields = ("evaluationId", "sessionId", "batchId", "submittedAt")
    required_item_string_fields = (
        "datasetGroup", "sampleId", "oriImagePath", "advImagePath",
        "reconOriModelPath", "reconAdvModelPath",
    )

    for record in records:
        source_record = record["source_record"]
        submission = record["submission"]
        evaluation_id = submission.get("evaluationId", "")
        submission_schema_valid = True

        for field in required_submission_fields:
            if not isinstance(submission.get(field), str) or not submission.get(field):
                submission_schema_valid = False
                add_issue(
                    issues, "error", "missing_submission_field",
                    "提交字段缺失或类型错误。", source_record=source_record,
                    evaluation_id=evaluation_id, field=field, value=submission.get(field),
                )

        started = parse_iso_time(submission.get("startedAt"))
        submitted = parse_iso_time(submission.get("submittedAt"))
        if submission.get("startedAt") is not None and started is None:
            add_issue(
                issues, "error", "invalid_started_at", "startedAt 不是有效 ISO 时间。",
                source_record=source_record, evaluation_id=evaluation_id,
                field="startedAt", value=submission.get("startedAt"),
            )
        if submitted is None:
            add_issue(
                issues, "error", "invalid_submitted_at", "submittedAt 不是有效 ISO 时间。",
                source_record=source_record, evaluation_id=evaluation_id,
                field="submittedAt", value=submission.get("submittedAt"),
            )

        duration_seconds: float | None = None
        if started and submitted:
            duration_seconds = (submitted - started).total_seconds()
            if duration_seconds <= 0:
                add_issue(
                    issues, "warning", "nonpositive_duration",
                    "submittedAt 不晚于 startedAt。",
                    source_record=source_record, evaluation_id=evaluation_id,
                    value=duration_seconds,
                )

        items = submission.get("items")
        if not isinstance(items, list):
            record["valid_for_analysis"] = False
            if record["included"]:
                record["exclusion_reason"] = "invalid_submission_schema"
            add_issue(
                issues, "error", "invalid_items", "items 必须是数组。",
                source_record=source_record, evaluation_id=evaluation_id,
                field="items", value=items,
            )
            continue

        item_count = len(items)
        item_modes: list[str] = []
        item_structures_valid = True
        for item in items:
            if not isinstance(item, dict):
                item_modes.append("invalid")
                item_structures_valid = False
                continue
            result = item.get("result")
            item_modes.append(result_mode(result) if isinstance(result, dict) else "invalid")
            if not isinstance(item.get("order"), int) or isinstance(item.get("order"), bool):
                item_structures_valid = False
            if any(
                not isinstance(item.get(field), str) or not item.get(field)
                for field in required_item_string_fields
            ):
                item_structures_valid = False

        all_new = bool(item_modes) and all(mode == "new" for mode in item_modes)
        all_legacy = bool(item_modes) and all(mode == "legacy" for mode in item_modes)
        valid_submission_mode = (
            (all_new and item_count == len(GROUP_ORDER))
            or (all_legacy and item_count in {14, 16})
        )
        if not item_structures_valid:
            add_issue(
                issues, "error", "invalid_submission_item_structure",
                "至少一个 item 缺少服务端要求的字段或 order 不是整数。",
                source_record=source_record, evaluation_id=evaluation_id,
            )
        if not valid_submission_mode:
            add_issue(
                issues, "error", "invalid_submission_result_mode",
                "提交必须是 14 项全新版记录，或 14/16 项全旧版记录；不能混合或包含无效 result。",
                source_record=source_record, evaluation_id=evaluation_id,
                value={"itemCount": item_count, "resultModes": dict(Counter(item_modes))},
            )
        submission_schema_valid = (
            submission_schema_valid and item_structures_valid and valid_submission_mode
        )
        record["valid_for_analysis"] = submission_schema_valid
        if record["included"] and not submission_schema_valid:
            record["exclusion_reason"] = "invalid_submission_schema"

        completed_count = submission.get("completedCount")
        total_count = submission.get("totalCount")
        if isinstance(total_count, int) and total_count != item_count:
            add_issue(
                issues, "warning", "total_count_mismatch",
                "totalCount 与 items 数量不一致。",
                source_record=source_record, evaluation_id=evaluation_id,
                value={"totalCount": total_count, "items": item_count},
            )
        if isinstance(completed_count, int) and completed_count != item_count:
            add_issue(
                issues, "warning", "completed_count_mismatch",
                "completedCount 与 items 数量不一致。",
                source_record=source_record, evaluation_id=evaluation_id,
                value={"completedCount": completed_count, "items": item_count},
            )

        orders = [item.get("order") for item in items if isinstance(item, dict)]
        if sorted(order for order in orders if isinstance(order, int)) != list(range(1, item_count + 1)):
            add_issue(
                issues, "warning", "invalid_item_order",
                "item.order 未完整覆盖 1..items.length。",
                source_record=source_record, evaluation_id=evaluation_id, value=orders,
            )

        groups = [item.get("datasetGroup") for item in items if isinstance(item, dict)]
        valid_groups = [group for group in groups if isinstance(group, str)]
        if item_count == len(GROUP_ORDER) and (
            len(valid_groups) != item_count
            or len(set(valid_groups)) != item_count
            or set(valid_groups) != set(GROUP_ORDER)
        ):
            add_issue(
                issues, "warning", "invalid_group_coverage",
                "14 项提交未恰好覆盖 A1-A10、B1-B4。",
                source_record=source_record, evaluation_id=evaluation_id, value=groups,
            )

        sample_ids = [
            item.get("sampleId") for item in items
            if isinstance(item, dict) and isinstance(item.get("sampleId"), str) and item.get("sampleId")
        ]
        duplicate_sample_ids = [key for key, count in Counter(sample_ids).items() if count > 1]
        if duplicate_sample_ids:
            add_issue(
                issues, "warning", "duplicate_sample_in_submission",
                "同一次提交中 sampleId 重复。",
                source_record=source_record, evaluation_id=evaluation_id,
                value=duplicate_sample_ids,
            )

        for item_index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                add_issue(
                    issues, "error", "invalid_item_type", "items 中的元素必须是对象。",
                    source_record=source_record, evaluation_id=evaluation_id,
                    item_index=item_index, value=item,
                )
                continue

            sample_id = item.get("sampleId", "")
            context = {
                "source_record": source_record,
                "evaluation_id": evaluation_id,
                "item_index": item_index,
                "sample_id": sample_id,
            }
            for field in required_item_string_fields:
                if not isinstance(item.get(field), str) or not item.get(field):
                    add_issue(
                        issues, "error", "missing_item_field",
                        "样本字段缺失或类型错误。",
                        field=field, value=item.get(field), **context,
                    )

            image_a_type = item.get("imageAType")
            image_b_type = item.get("imageBType")
            result = item.get("result")
            if not isinstance(result, dict):
                add_issue(
                    issues, "error", "invalid_result", "result 必须是对象。",
                    field="result", value=result, **context,
                )
                result = {}

            mode = result_mode(result)
            valid_image_layout = (
                is_allowed_string(image_a_type, IMAGE_TYPE_VALUES)
                and is_allowed_string(image_b_type, IMAGE_TYPE_VALUES)
                and image_a_type != image_b_type
            )
            if not valid_image_layout:
                add_issue(
                    issues, "warning" if mode == "legacy" else "error",
                    "invalid_image_layout",
                    (
                        "旧记录缺少可靠的 imageAType/imageBType，原图选择将优先使用记录的类型字段。"
                        if mode == "legacy"
                        else "imageAType/imageBType 必须恰好包含 ori 和 adv。"
                    ),
                    field="imageAType,imageBType",
                    value=[image_a_type, image_b_type], **context,
                )
            if mode == "invalid":
                add_issue(
                    issues, "error", "invalid_result_mode",
                    "result 既不符合新版选项格式，也不符合旧版数字评分格式。",
                    field="result", **context,
                )
            if mode != "legacy":
                validate_option(result, "imageStealthJudgment", STEALTH_VALUES, issues, context)
                validate_option(result, "imageStealthConfidence", CONFIDENCE_VALUES, issues, context)
                validate_option(result, "attackEffectivenessJudgment", ATTACK_VALUES, issues, context)
                validate_option(result, "attackEffectivenessConfidence", CONFIDENCE_VALUES, issues, context)

            stealth = result.get("imageStealthJudgment")
            choice = result.get("subjectiveOriginalChoice")
            stored_choice_type = result.get("subjectiveOriginalChoiceType")
            requires_choice = is_allowed_string(stealth, {"similar", "different"})
            if requires_choice and not is_allowed_string(choice, IMAGE_SLOT_VALUES):
                add_issue(
                    issues, "error", "missing_original_choice",
                    "similar/different 判断必须选择图像 A 或 B。",
                    field="subjectiveOriginalChoice", value=choice, **context,
                )
            if requires_choice and not is_allowed_string(stored_choice_type, IMAGE_TYPE_VALUES):
                add_issue(
                    issues, "warning" if mode == "legacy" else "error",
                    (
                        "missing_original_choice_type"
                        if stored_choice_type is None
                        else "invalid_original_choice_type"
                    ),
                    (
                        "缺少 subjectiveOriginalChoiceType；若 A/B 类型有效，分析时会据此推导。"
                        if stored_choice_type is None
                        else "subjectiveOriginalChoiceType 必须是 ori 或 adv。"
                    ),
                    field="subjectiveOriginalChoiceType", value=stored_choice_type,
                    **context,
                )
            if stealth == "identical" and (choice is not None or stored_choice_type is not None):
                add_issue(
                    issues, "warning", "unexpected_original_choice",
                    "identical 判断下主观原图选择应为 null。",
                    field="subjectiveOriginalChoice", value=choice, **context,
                )

            derived_choice_type: str | None = None
            if choice == "imageA" and is_allowed_string(image_a_type, IMAGE_TYPE_VALUES):
                derived_choice_type = image_a_type
            elif choice == "imageB" and is_allowed_string(image_b_type, IMAGE_TYPE_VALUES):
                derived_choice_type = image_b_type

            choice_type_for_analysis: str | None = None
            if derived_choice_type and is_allowed_string(stored_choice_type, IMAGE_TYPE_VALUES):
                if derived_choice_type != stored_choice_type:
                    add_issue(
                        issues, "error", "original_choice_type_mismatch",
                        "subjectiveOriginalChoiceType 与所选 A/B 的真实类型不一致。",
                        field="subjectiveOriginalChoiceType",
                        value={"stored": stored_choice_type, "derived": derived_choice_type},
                        **context,
                    )
                else:
                    choice_type_for_analysis = derived_choice_type
            elif derived_choice_type:
                choice_type_for_analysis = derived_choice_type
            elif (
                mode == "legacy"
                and is_allowed_string(choice, IMAGE_SLOT_VALUES)
                and is_allowed_string(stored_choice_type, IMAGE_TYPE_VALUES)
            ):
                choice_type_for_analysis = stored_choice_type

            group = item.get("datasetGroup", "")
            group_directory, group_name = infer_group_metadata(
                group, item.get("oriImagePath"), item.get("advImagePath"),
            )

            metadata = {
                "dataset_group": group,
                "group_directory": group_directory,
                "ori_image_path": item.get("oriImagePath", ""),
                "adv_image_path": item.get("advImagePath", ""),
                "gt_model_path": item.get("gtModelPath", ""),
                "recon_ori_model_path": item.get("reconOriModelPath", ""),
                "recon_adv_model_path": item.get("reconAdvModelPath", ""),
            }
            if (
                record["included"]
                and record["valid_for_analysis"]
                and isinstance(sample_id, str)
                and sample_id
                and sample_id in sample_metadata
                and sample_metadata[sample_id] != metadata
            ):
                add_issue(
                    issues, "error", "inconsistent_sample_metadata",
                    "同一 sampleId 在不同记录中的分组或资源路径不一致。",
                    value={"first": sample_metadata[sample_id], "current": metadata}, **context,
                )
                inconsistent_sample_ids.add(sample_id)
            elif (
                record["included"]
                and record["valid_for_analysis"]
                and isinstance(sample_id, str)
                and sample_id
            ):
                sample_metadata[sample_id] = metadata

            duration_flag = ""
            if duration_seconds is not None:
                if duration_seconds > 24 * 3600:
                    duration_flag = "over_24h"
                elif duration_seconds > 3600:
                    duration_flag = "over_1h"
                elif 0 < duration_seconds < 120:
                    duration_flag = "under_120s"

            response = {
                "source_record": source_record,
                "evaluation_id": evaluation_id,
                "session_id": submission.get("sessionId", ""),
                "batch_id": submission.get("batchId", ""),
                "started_at": submission.get("startedAt", ""),
                "submitted_at": submission.get("submittedAt", ""),
                "duration_seconds": duration_seconds,
                "duration_flag": duration_flag,
                "item_index": item_index,
                "order": item.get("order", ""),
                "dataset_group": group,
                "group_directory": group_directory,
                "group_name": group_name,
                "sample_id": sample_id,
                "image_a_type": image_a_type,
                "image_b_type": image_b_type,
                "imageStealthJudgment": result.get("imageStealthJudgment"),
                "imageStealthConfidence": result.get("imageStealthConfidence"),
                "subjectiveOriginalChoice": choice,
                "subjectiveOriginalChoiceType": stored_choice_type,
                "analysisOriginalChoiceType": choice_type_for_analysis,
                "original_choice_correct": (
                    choice_type_for_analysis == "ori" if requires_choice and choice_type_for_analysis else None
                ),
                "attackEffectivenessJudgment": result.get("attackEffectivenessJudgment"),
                "attackEffectivenessConfidence": result.get("attackEffectivenessConfidence"),
                "legacy_attack_effectiveness": result.get("attackEffectiveness"),
                "legacy_image_identity_judgment": result.get("imageIdentityJudgment"),
                "legacy_image_identity_confidence": result.get("imageIdentityConfidence"),
                "comment": result.get("comment", ""),
                "result_mode": mode,
                "ori_image_path": item.get("oriImagePath", ""),
                "adv_image_path": item.get("advImagePath", ""),
                "gt_model_path": item.get("gtModelPath", ""),
                "recon_ori_model_path": item.get("reconOriModelPath", ""),
                "recon_adv_model_path": item.get("reconAdvModelPath", ""),
                "included": record["included"],
                "valid_for_analysis": record["valid_for_analysis"],
                "exclusion_reason": record["exclusion_reason"],
            }
            responses.append(response)
    if inconsistent_sample_ids:
        for response in responses:
            sample_id = response.get("sample_id")
            if isinstance(sample_id, str) and sample_id in inconsistent_sample_ids:
                response["valid_for_analysis"] = False
                if response.get("included"):
                    response["exclusion_reason"] = "inconsistent_sample_metadata"
    return responses


def option_label(field: str, value: Any) -> str:
    return dict(OPTION_SPECS[field]).get(value, "")


def is_field_eligible(response: dict[str, Any], field: str) -> bool:
    if field in ORIGINAL_CHOICE_FIELDS:
        return is_allowed_string(
            response.get("imageStealthJudgment"), {"similar", "different"},
        )
    return True


def distribution(
    responses: Sequence[dict[str, Any]],
    field: str,
) -> dict[str, Any]:
    allowed = [value for value, _ in OPTION_SPECS[field]]
    allowed_set = set(allowed)
    eligible = [response for response in responses if is_field_eligible(response, field)]
    counts: Counter[str] = Counter()
    missing_n = 0
    invalid_n = 0
    for response in eligible:
        value = response.get(field)
        if value is None or value == "":
            missing_n += 1
        elif is_allowed_string(value, allowed_set):
            counts[value] += 1
        else:
            invalid_n += 1
    valid_n = sum(counts.values())
    values: dict[str, dict[str, Any]] = {}
    for value, label in OPTION_SPECS[field]:
        count = counts[value]
        values[value] = {
            "label": label,
            "count": count,
            "percent_of_eligible": percent(count, len(eligible)),
            "percent_of_valid": percent(count, valid_n),
        }
    return {
        "field": field,
        "field_label": FIELD_LABELS[field],
        "eligible_n": len(eligible),
        "valid_n": valid_n,
        "missing_n": missing_n,
        "invalid_n": invalid_n,
        "values": values,
    }


def percent(numerator: int | float, denominator: int | float) -> float | None:
    if denominator == 0:
        return None
    return round(float(numerator) / float(denominator) * 100, 4)


def is_categorical_success_response(response: dict[str, Any]) -> bool:
    """评价同时具有合法三档选项和置信度时，才进入成功率公共分母。"""
    return (
        is_allowed_string(response.get("imageStealthJudgment"), STEALTH_VALUES)
        and is_allowed_string(
            response.get("attackEffectivenessJudgment"), ATTACK_VALUES,
        )
        and is_allowed_string(
            response.get("imageStealthConfidence"), set(CONFIDENCE_WEIGHTS),
        )
        and is_allowed_string(
            response.get("attackEffectivenessConfidence"), set(CONFIDENCE_WEIGHTS),
        )
    )


def success_metrics(responses: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """计算纳入原图误判和置信度权重的 2D/3D/联合指标。

    ``metrics`` 是置信度加权后的主指标，``unweighted_metrics`` 是逐评价
    等权对照。2D 中，identical 或把 adv 误认为 ori 均为严格成功；宽松
    成功还包含 similar 且认对原图的评价。三档得分中，原图误判按 1 分，
    否则 identical/similar/different 分别为 1/0.5/0。联合权重为两项置信
    度权重的几何平均。得分乘 100 后仍是得分，不是成功概率。
    """
    valid = [response for response in responses if is_categorical_success_response(response)]
    denominator = len(valid)
    stealth_counts = Counter(
        response["imageStealthJudgment"] for response in valid
    )
    attack_counts = Counter(
        response["attackEffectivenessJudgment"] for response in valid
    )
    raw_values: dict[str, list[float]] = {key: [] for key in SUCCESS_METRIC_KEYS}
    metric_weights: dict[str, list[float]] = {key: [] for key in SUCCESS_METRIC_KEYS}
    wrong_original_n = 0
    original_choice_eligible_n = 0
    for response in valid:
        stealth = response["imageStealthJudgment"]
        attack = response["attackEffectivenessJudgment"]
        original_choice_eligible = stealth in {"similar", "different"}
        wrong_original = (
            original_choice_eligible
            and response.get("analysisOriginalChoiceType") == "adv"
        )
        original_choice_eligible_n += int(original_choice_eligible)
        wrong_original_n += int(wrong_original)

        stealth_strict = float(stealth == "identical" or wrong_original)
        stealth_lenient = float(
            stealth in {"identical", "similar"} or wrong_original
        )
        stealth_score = (
            1.0 if stealth == "identical" or wrong_original
            else 0.5 if stealth == "similar"
            else 0.0
        )
        attack_strict = float(attack == "completely_different")
        attack_lenient = float(attack != "no_obvious_difference")
        attack_score = (
            1.0 if attack == "completely_different"
            else 0.5 if attack == "somewhat_different"
            else 0.0
        )
        values = {
            "stealth_strict": stealth_strict,
            "stealth_lenient": stealth_lenient,
            "stealth_weighted_score": stealth_score,
            "attack_strict": attack_strict,
            "attack_lenient": attack_lenient,
            "attack_weighted_score": attack_score,
            "joint_strict": stealth_strict * attack_strict,
            "joint_lenient": stealth_lenient * attack_lenient,
        }
        stealth_weight = CONFIDENCE_WEIGHTS[response["imageStealthConfidence"]]
        attack_weight = CONFIDENCE_WEIGHTS[response["attackEffectivenessConfidence"]]
        joint_weight = math.sqrt(stealth_weight * attack_weight)
        for key, value in values.items():
            raw_values[key].append(value)
            metric_weights[key].append(
                stealth_weight if key.startswith("stealth_")
                else attack_weight if key.startswith("attack_")
                else joint_weight
            )

    raw_numerators = {key: round(sum(values), 4) for key, values in raw_values.items()}
    weighted_numerators = {
        key: round(sum(value * weight for value, weight in zip(raw_values[key], metric_weights[key])), 6)
        for key in SUCCESS_METRIC_KEYS
    }
    weighted_denominators = {
        key: round(sum(metric_weights[key]), 6)
        for key in SUCCESS_METRIC_KEYS
    }
    return {
        "valid_n": denominator,
        "excluded_n": len(responses) - denominator,
        "stealth_counts": {
            value: stealth_counts[value]
            for value, _ in OPTION_SPECS["imageStealthJudgment"]
        },
        "attack_counts": {
            value: attack_counts[value]
            for value, _ in OPTION_SPECS["attackEffectivenessJudgment"]
        },
        "original_choice_eligible_n": original_choice_eligible_n,
        "wrong_original_n": wrong_original_n,
        "raw_numerators": raw_numerators,
        "weighted_numerators": weighted_numerators,
        "weighted_denominators": weighted_denominators,
        "metrics": {
            key: percent(weighted_numerators[key], weighted_denominators[key])
            for key in SUCCESS_METRIC_KEYS
        },
        "unweighted_metrics": {
            key: percent(raw_numerators[key], denominator)
            for key in SUCCESS_METRIC_KEYS
        },
    }


def macro_success_metrics(
    sample_metric_rows: Sequence[dict[str, Any]],
) -> dict[str, float | None]:
    """对样本指标做等权算术平均；无有效分母的样本不参与该项平均。"""
    result: dict[str, float | None] = {}
    for key in SUCCESS_METRIC_KEYS:
        values = [
            row.get(key)
            for row in sample_metric_rows
            if isinstance(row.get(key), (int, float))
            and not isinstance(row.get(key), bool)
        ]
        result[key] = round(statistics.fmean(values), 4) if values else None
    return result


def original_choice_stats(responses: Sequence[dict[str, Any]]) -> dict[str, Any]:
    eligible = [
        response for response in responses
        if is_allowed_string(
            response.get("imageStealthJudgment"), {"similar", "different"},
        )
    ]
    answered = [
        response for response in eligible
        if is_allowed_string(response.get("subjectiveOriginalChoice"), IMAGE_SLOT_VALUES)
        and is_allowed_string(response.get("analysisOriginalChoiceType"), IMAGE_TYPE_VALUES)
    ]
    correct = sum(response.get("analysisOriginalChoiceType") == "ori" for response in answered)
    wrong = sum(response.get("analysisOriginalChoiceType") == "adv" for response in answered)
    lower, upper = wilson_interval(correct, len(answered))
    return {
        "eligible_n": len(eligible),
        "answered_n": len(answered),
        "missing_or_invalid_n": len(eligible) - len(answered),
        "correct_n": correct,
        "wrong_n": wrong,
        "accuracy_percent": percent(correct, len(answered)),
        "accuracy_naive_wilson_95_low_percent": lower,
        "accuracy_naive_wilson_95_high_percent": upper,
    }


def wilson_interval(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float | None, float | None]:
    if total <= 0:
        return None, None
    proportion = successes / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(
        proportion * (1 - proportion) / total + z * z / (4 * total * total)
    ) / denominator
    return round(max(0.0, center - margin) * 100, 4), round(min(1.0, center + margin) * 100, 4)


def consensus_stats(
    responses: Sequence[dict[str, Any]],
    field: str,
) -> dict[str, Any]:
    allowed = [value for value, _ in OPTION_SPECS[field]]
    counts = Counter(response.get(field) for response in responses if response.get(field) in allowed)
    valid_n = sum(counts.values())
    if valid_n == 0:
        return {
            "valid_n": 0, "modes": [], "agreement_percent": None,
            "normalized_entropy": None,
        }
    largest = max(counts.values())
    modes = [value for value in allowed if counts[value] == largest]
    probabilities = [counts[value] / valid_n for value in allowed if counts[value]]
    entropy = -sum(probability * math.log(probability) for probability in probabilities)
    normalized_entropy = entropy / math.log(len(allowed)) if len(allowed) > 1 else 0.0
    return {
        "valid_n": valid_n,
        "modes": modes,
        "agreement_percent": percent(largest, valid_n),
        "normalized_entropy": round(normalized_entropy, 6),
    }


def flatten_distributions(
    target: dict[str, Any],
    responses: Sequence[dict[str, Any]],
) -> None:
    for field in OPTION_SPECS:
        stats = distribution(responses, field)
        prefix = FIELD_PREFIXES[field]
        target[f"{prefix}_eligible_n"] = stats["eligible_n"]
        target[f"{prefix}_valid_n"] = stats["valid_n"]
        target[f"{prefix}_missing_n"] = stats["missing_n"]
        target[f"{prefix}_invalid_n"] = stats["invalid_n"]
        for value, _ in OPTION_SPECS[field]:
            value_stats = stats["values"][value]
            target[f"{prefix}_{value}_n"] = value_stats["count"]
            target[f"{prefix}_{value}_pct_valid"] = value_stats["percent_of_valid"]


def build_sample_rows(responses: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    by_sample: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for response in responses:
        by_sample[str(response.get("sample_id", ""))].append(response)

    rows: list[dict[str, Any]] = []
    for sample_id, sample_responses in by_sample.items():
        first = sample_responses[0]
        row: dict[str, Any] = {
            "sample_id": sample_id,
            "dataset_group": first.get("dataset_group", ""),
            "group_directory": first.get("group_directory", ""),
            "group_name": first.get("group_name", ""),
            "response_count": len(sample_responses),
            "unique_session_count": len({response.get("session_id") for response in sample_responses}),
            "comment_count": sum(bool(str(response.get("comment", "")).strip()) for response in sample_responses),
            "ori_image_path": first.get("ori_image_path", ""),
            "adv_image_path": first.get("adv_image_path", ""),
            "gt_model_path": first.get("gt_model_path", ""),
            "recon_ori_model_path": first.get("recon_ori_model_path", ""),
            "recon_adv_model_path": first.get("recon_adv_model_path", ""),
        }
        flatten_distributions(row, sample_responses)
        for field, prefix in (
            ("imageStealthJudgment", "stealth"),
            ("attackEffectivenessJudgment", "attack"),
        ):
            consensus = consensus_stats(sample_responses, field)
            row[f"{prefix}_consensus"] = "|".join(consensus["modes"])
            row[f"{prefix}_agreement_pct"] = consensus["agreement_percent"]
            row[f"{prefix}_normalized_entropy"] = consensus["normalized_entropy"]

        original = original_choice_stats(sample_responses)
        row.update({f"original_identification_{key}": value for key, value in original.items()})
        rows.append(row)

    return sorted(rows, key=lambda row: (
        GROUP_INDEX.get(str(row.get("dataset_group")), 999),
        str(row.get("sample_id", "")),
    ))


def build_group_rows(
    responses: Sequence[dict[str, Any]],
    sample_rows: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    samples_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for response in responses:
        by_group[str(response.get("dataset_group", ""))].append(response)
    for row in sample_rows:
        samples_by_group[str(row.get("dataset_group", ""))].append(row)

    rows: list[dict[str, Any]] = []
    for group, group_responses in by_group.items():
        first = group_responses[0]
        row: dict[str, Any] = {
            "dataset_group": group,
            "group_directory": first.get("group_directory", ""),
            "group_name": first.get("group_name", ""),
            "sample_count": len(samples_by_group[group]),
            "response_count": len(group_responses),
            "unique_session_count": len({response.get("session_id") for response in group_responses}),
        }
        flatten_distributions(row, group_responses)
        original = original_choice_stats(group_responses)
        row.update({f"original_identification_{key}": value for key, value in original.items()})

        for field, prefix in FIELD_PREFIXES.items():
            for value, _ in OPTION_SPECS[field]:
                column = f"{prefix}_{value}_pct_valid"
                sample_percentages = [
                    sample[column]
                    for sample in samples_by_group[group]
                    if sample.get(column) is not None
                ]
                row[f"{prefix}_{value}_macro_pct"] = (
                    round(statistics.fmean(sample_percentages), 4) if sample_percentages else None
                )
        rows.append(row)

    return sorted(rows, key=lambda row: (
        GROUP_INDEX.get(str(row.get("dataset_group")), 999),
        str(row.get("dataset_group", "")),
    ))


def option_rows(
    responses: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in OPTION_SPECS:
        stats = distribution(responses, field)
        for value, label in OPTION_SPECS[field]:
            value_stats = stats["values"][value]
            rows.append({
                "field": field,
                "field_label": FIELD_LABELS[field],
                "eligible_n": stats["eligible_n"],
                "valid_n": stats["valid_n"],
                "missing_n": stats["missing_n"],
                "invalid_n": stats["invalid_n"],
                "option": value,
                "option_label": label,
                "count": value_stats["count"],
                "percent_of_eligible": value_stats["percent_of_eligible"],
                "percent_of_valid": value_stats["percent_of_valid"],
            })
    return rows


def cross_tab(
    responses: Sequence[dict[str, Any]],
    table_name: str,
    row_field: str,
    column_field: str,
) -> list[dict[str, Any]]:
    row_values = [value for value, _ in OPTION_SPECS[row_field]]
    column_values = [value for value, _ in OPTION_SPECS[column_field]]
    valid_pairs = [
        response for response in responses
        if response.get(row_field) in row_values and response.get(column_field) in column_values
    ]
    counts = Counter((response[row_field], response[column_field]) for response in valid_pairs)
    row_totals = Counter(response[row_field] for response in valid_pairs)
    rows: list[dict[str, Any]] = []
    for row_value in row_values:
        for column_value in column_values:
            count = counts[(row_value, column_value)]
            rows.append({
                "table": table_name,
                "row_field": row_field,
                "row_value": row_value,
                "row_label": option_label(row_field, row_value),
                "column_field": column_field,
                "column_value": column_value,
                "column_label": option_label(column_field, column_value),
                "valid_pair_n": len(valid_pairs),
                "count": count,
                "percent_of_valid_pairs": percent(count, len(valid_pairs)),
                "row_percent": percent(count, row_totals[row_value]),
            })
    return rows


def percentile(values: Sequence[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def duration_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    parsed_durations: list[float] = []
    submitted_times: list[datetime] = []
    for record in records:
        if not record.get("included") or not record.get("valid_for_analysis"):
            continue
        submission = record["submission"]
        started = parse_iso_time(submission.get("startedAt"))
        submitted = parse_iso_time(submission.get("submittedAt"))
        if submitted:
            submitted_times.append(submitted)
        if started and submitted:
            parsed_durations.append((submitted - started).total_seconds())

    positive_durations = [duration for duration in parsed_durations if duration > 0]

    return {
        "parsed_duration_n": len(parsed_durations),
        "valid_positive_duration_n": len(positive_durations),
        "minimum_seconds": round(min(positive_durations), 3) if positive_durations else None,
        "median_seconds": round(statistics.median(positive_durations), 3) if positive_durations else None,
        "p90_seconds": round(percentile(positive_durations, 0.9), 3) if positive_durations else None,
        "maximum_seconds": round(max(positive_durations), 3) if positive_durations else None,
        "under_120_seconds_n": sum(duration < 120 for duration in positive_durations),
        "over_1_hour_n": sum(duration > 3600 for duration in positive_durations),
        "over_24_hours_n": sum(duration > 24 * 3600 for duration in positive_durations),
        "nonpositive_n": sum(duration <= 0 for duration in parsed_durations),
        "first_submitted_at": min(submitted_times).isoformat().replace("+00:00", "Z") if submitted_times else None,
        "last_submitted_at": max(submitted_times).isoformat().replace("+00:00", "Z") if submitted_times else None,
    }


def unique_nonempty_strings(values: Iterable[Any]) -> int:
    return len({value for value in values if isinstance(value, str) and value})


def build_overview(
    raw_record_count: int,
    records: Sequence[dict[str, Any]],
    raw_responses: Sequence[dict[str, Any]],
    analyzed_responses: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    included_records = [
        record for record in records
        if record.get("included") and record.get("valid_for_analysis")
    ]
    duplicate_excluded_records = [
        record for record in records
        if not record.get("included") and record.get("valid_for_analysis")
    ]
    invalid_records = [record for record in records if not record.get("valid_for_analysis")]
    session_submission_counts = Counter(
        record["submission"].get("sessionId") for record in included_records
    )
    sample_counts = Counter(response.get("sample_id") for response in analyzed_responses)
    batch_prefixes = Counter()
    for record in included_records:
        batch_id = str(record["submission"].get("batchId", ""))
        if batch_id.startswith("draw_"):
            batch_prefixes["draw"] += 1
        elif batch_id.startswith("batch_"):
            batch_prefixes["batch"] += 1
        else:
            batch_prefixes["other"] += 1
    return {
        "raw_record_count": raw_record_count,
        "unparsed_record_count": raw_record_count - len(records),
        "parsed_submission_count": len(records),
        "analyzed_submission_count": len(included_records),
        "excluded_submission_count": raw_record_count - len(included_records),
        "duplicate_excluded_submission_count": len(duplicate_excluded_records),
        "invalid_parsed_submission_count": len(invalid_records),
        "raw_item_response_count": len(raw_responses),
        "analyzed_item_response_count": len(analyzed_responses),
        "excluded_item_response_count": len(raw_responses) - len(analyzed_responses),
        "raw_unique_evaluation_id_count": unique_nonempty_strings(
            record["submission"].get("evaluationId") for record in records
        ),
        "included_unique_evaluation_id_count": unique_nonempty_strings(
            record["submission"].get("evaluationId") for record in included_records
        ),
        "included_unique_session_id_count": unique_nonempty_strings(
            record["submission"].get("sessionId") for record in included_records
        ),
        "included_unique_batch_id_count": unique_nonempty_strings(
            record["submission"].get("batchId") for record in included_records
        ),
        "unique_sample_id_count": len(sample_counts),
        "dataset_group_count": len({response.get("dataset_group") for response in analyzed_responses}),
        "sample_response_count_min": min(sample_counts.values()) if sample_counts else None,
        "sample_response_count_mean": round(statistics.fmean(sample_counts.values()), 4) if sample_counts else None,
        "sample_response_count_max": max(sample_counts.values()) if sample_counts else None,
        "sessions_with_multiple_submissions": sum(count > 1 for count in session_submission_counts.values()),
        "maximum_submissions_in_one_session": max(session_submission_counts.values()) if session_submission_counts else None,
        "batch_id_prefix_counts": dict(sorted(batch_prefixes.items())),
    }


def legacy_summary(responses: Sequence[dict[str, Any]]) -> dict[str, Any]:
    def numeric_histogram(field: str) -> dict[str, int]:
        counts: Counter[float] = Counter()
        for response in responses:
            value = response.get(field)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
            ):
                counts[float(value)] += 1
        return {
            str(int(value)) if value.is_integer() else str(value): counts[value]
            for value in sorted(counts)
        }

    identity_judgments = Counter(
        str(response["legacy_image_identity_judgment"])
        for response in responses
        if response.get("legacy_image_identity_judgment") is not None
    )
    return {
        "note": "旧版数字评分单独统计，未折算为新版三档选项。",
        "attack_effectiveness_histogram": numeric_histogram("legacy_attack_effectiveness"),
        "image_identity_judgment_histogram": dict(sorted(identity_judgments.items())),
        "image_identity_confidence_histogram": numeric_histogram("legacy_image_identity_confidence"),
    }


def csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def write_csv(path: Path, rows: Sequence[dict[str, Any]], fieldnames: Sequence[str] | None = None) -> None:
    if fieldnames is None:
        fieldnames = []
        seen: set[str] = set()
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: csv_value(row.get(key)) for key in fieldnames})


def format_percent(value: Any) -> str:
    return "-" if value is None else f"{float(value):.2f}%"


def markdown_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    def escape(value: Any) -> str:
        if value is None:
            return "-"
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = [
        "| " + " | ".join(escape(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(escape(value) for value in row) + " |" for row in rows)
    return "\n".join(lines)


def render_report(
    input_path: Path,
    input_sha256: str,
    dedupe: str,
    overview: dict[str, Any],
    overall_options: Sequence[dict[str, Any]],
    overall_original: dict[str, Any],
    cross_tabs: Sequence[dict[str, Any]],
    group_rows: Sequence[dict[str, Any]],
    sample_rows: Sequence[dict[str, Any]],
    issues: Sequence[dict[str, Any]],
    duplicates: Sequence[dict[str, Any]],
    durations: dict[str, Any],
    result_modes: Counter[str],
    top_disputed: int,
) -> str:
    lines = [
        "# TRELLIS 主观评测数据分析",
        "",
        f"- 输入：`{input_path}`",
        f"- SHA-256：`{input_sha256}`",
        f"- 去重策略：`{dedupe}`",
        f"- 原始提交：{overview['raw_record_count']}；纳入分析：{overview['analyzed_submission_count']}；排除：{overview['excluded_submission_count']}",
        f"- 原始样本评价：{overview['raw_item_response_count']}；纳入分析：{overview['analyzed_item_response_count']}",
        f"- 唯一样本：{overview['unique_sample_id_count']}；数据组：{overview['dataset_group_count']}；会话 ID：{overview['included_unique_session_id_count']}",
        "",
        "> `sessionId` 只是浏览器评测会话标识，不能直接解释为独立用户人数。",
        "",
        "## 总体选项分布",
        "",
    ]

    by_field: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in overall_options:
        by_field[row["field"]].append(row)
    for field in OPTION_SPECS:
        rows = by_field[field]
        lines.extend([
            f"### {FIELD_LABELS[field]}",
            "",
            markdown_table(
                ["选项", "计数", "占有效回答"],
                [
                    [f"{row['option_label']} (`{row['option']}`)", row["count"], format_percent(row["percent_of_valid"])]
                    for row in rows
                ],
            ),
            "",
        ])
        if rows and (rows[0]["missing_n"] or rows[0]["invalid_n"]):
            lines.append(
                f"有效 {rows[0]['valid_n']}，缺失 {rows[0]['missing_n']}，非法 {rows[0]['invalid_n']}。"
            )
            lines.append("")

    lines.extend([
        "## 主观原图识别",
        "",
        "只在隐蔽性判断为 `similar` 或 `different` 时进入分母；`identical` 下的 null 是“不适用”，不是缺失。",
        "",
        f"- 需选择：{overall_original['eligible_n']}；有效选择：{overall_original['answered_n']}。",
        f"- 选中真实原图：{overall_original['correct_n']}；误选对抗图：{overall_original['wrong_n']}。",
        f"- 条件识别准确率：{format_percent(overall_original['accuracy_percent'])}（朴素描述性 Wilson 95% 区间 {format_percent(overall_original['accuracy_naive_wilson_95_low_percent'])}–{format_percent(overall_original['accuracy_naive_wilson_95_high_percent'])}）。该区间未校正 sample/session 聚类，不应用作总体推断区间。",
        "",
        "## 2D 隐蔽性 × 3D 攻击有效性交叉表",
        "",
    ])

    stealth_attack = [row for row in cross_tabs if row["table"] == "stealth_by_attack"]
    attack_values = [value for value, _ in OPTION_SPECS["attackEffectivenessJudgment"]]
    cross_lookup = {(row["row_value"], row["column_value"]): row for row in stealth_attack}
    cross_rows: list[list[Any]] = []
    for stealth_value, stealth_label in OPTION_SPECS["imageStealthJudgment"]:
        cross_rows.append([
            f"{stealth_label} (`{stealth_value}`)",
            *[
                cross_lookup[(stealth_value, attack_value)]["count"]
                for attack_value in attack_values
            ],
        ])
    lines.extend([
        markdown_table(
            ["2D \\ 3D", *[option_label("attackEffectivenessJudgment", value) for value in attack_values]],
            cross_rows,
        ),
        "",
        "## 按数据组汇总",
        "",
        "组内比例是逐条评价的微平均；`sample_analysis.csv` 还保留每个样本的独立分母。",
        "",
        markdown_table(
            ["组", "样本", "评价", "完全一致", "区别显著", "攻击完全不同", "攻击无明显差异", "原图识别准确率"],
            [
                [
                    row["dataset_group"], row["sample_count"], row["response_count"],
                    format_percent(row.get("stealth_identical_pct_valid")),
                    format_percent(row.get("stealth_different_pct_valid")),
                    format_percent(row.get("attack_completely_different_pct_valid")),
                    format_percent(row.get("attack_no_obvious_difference_pct_valid")),
                    format_percent(row.get("original_identification_accuracy_percent")),
                ]
                for row in group_rows
            ],
        ),
        "",
        "## 低一致性样本",
        "",
        f"多数选项占比越低、归一化熵越高，说明同一样本的主观分歧越大。完整 {overview['unique_sample_id_count']} 个样本见 `sample_analysis.csv`；以下仅作探索性排序。",
        "",
    ])

    limit = max(0, top_disputed)
    for prefix, title in (("stealth", "2D 隐蔽性"), ("attack", "3D 攻击有效性")):
        disputed = sorted(
            [
                row for row in sample_rows
                if row.get(f"{prefix}_agreement_pct") is not None
                and int(row.get(f"{prefix}_valid_n") or 0) >= 2
            ],
            key=lambda row: (
                float(row[f"{prefix}_agreement_pct"]),
                -float(row.get(f"{prefix}_normalized_entropy") or 0),
                str(row["sample_id"]),
            ),
        )[:limit]
        lines.extend([
            f"### {title}",
            "",
            markdown_table(
                ["样本", "组", "评价数", "多数选项", "多数占比", "归一化熵"],
                [
                    [
                        row["sample_id"], row["dataset_group"], row["response_count"],
                        row[f"{prefix}_consensus"],
                        format_percent(row[f"{prefix}_agreement_pct"]),
                        row[f"{prefix}_normalized_entropy"],
                    ]
                    for row in disputed
                ],
            ),
            "",
        ])

    issue_severity_counts = Counter(str(issue["severity"]) for issue in issues)
    issue_code_counts = Counter(str(issue["code"]) for issue in issues)
    lines.extend([
        "## 数据质量与口径",
        "",
        f"- 结果模式：{dict(sorted(result_modes.items()))}。",
        f"- 无法解析记录：{overview['unparsed_record_count']}；结构无效提交：{overview['invalid_parsed_submission_count']}；因重复重试排除：{overview['duplicate_excluded_submission_count']}。",
        f"- 原文件唯一 evaluationId：{overview['raw_unique_evaluation_id_count']}；纳入分析的唯一 evaluationId：{overview['included_unique_evaluation_id_count']}。",
        f"- 重复审计记录：{len(duplicates)}；错误/警告/信息：{issue_severity_counts.get('error', 0)}/{issue_severity_counts.get('warning', 0)}/{issue_severity_counts.get('info', 0)}。",
        f"- 每样本评价数：最少 {overview['sample_response_count_min']}、平均 {overview['sample_response_count_mean']}、最多 {overview['sample_response_count_max']}。",
        f"- 提交耗时中位数：{durations['median_seconds']} 秒；P90：{durations['p90_seconds']} 秒；少于 120 秒 {durations['under_120_seconds_n']} 次；超过 1 小时 {durations['over_1_hour_n']} 次；超过 24 小时 {durations['over_24_hours_n']} 次。长耗时可能来自页面挂起，不应直接解释为实际操作时长。",
        f"- 问题类型计数：{dict(sorted(issue_code_counts.items())) if issue_code_counts else '{}'}。",
        "- `draw_...` 与 `batch_...` 都只是批次标识；脚本不会按 batchId 或 sampleId 全局去重。",
        "- 旧版数字型 `attackEffectiveness` 若存在会单列到 JSON，不会擅自折算成新版三档分类。",
        "- 本报告不把分类选项强行映射为平均分或置信度加权总分。",
        "",
        "## 输出文件",
        "",
        "- `analysis.json`：完整结构化统计。",
        "- `overall_options.csv`：总体各字段选项计数与比例。",
        f"- `groups.csv`：{overview['dataset_group_count']} 个数据组的微平均与样本级宏平均。",
        "- `sample_analysis.csv`：每个 sampleId 的各选项计数、比例、一致性与识别准确率。",
        "- `responses.csv`：去重后逐条样本评价长表。",
        "- `cross_tabs.csv`：选项交叉表。",
        "- `quality_issues.csv`：解析、结构与选项质量问题。",
        "- `duplicates.csv`：重复提交保留/排除审计。",
        "",
    ])
    return "\n".join(lines)


def ensure_output_paths(output_dir: Path, overwrite: bool) -> dict[str, Path]:
    paths = {
        "analysis": output_dir / "analysis.json",
        "report": output_dir / "report.md",
        "overall": output_dir / "overall_options.csv",
        "groups": output_dir / "groups.csv",
        "samples": output_dir / "sample_analysis.csv",
        "responses": output_dir / "responses.csv",
        "cross_tabs": output_dir / "cross_tabs.csv",
        "issues": output_dir / "quality_issues.csv",
        "duplicates": output_dir / "duplicates.csv",
    }
    existing = [path for path in paths.values() if path.exists()]
    if existing and not overwrite:
        rendered = "\n".join(f"  - {path}" for path in existing)
        raise FileExistsError(
            "以下输出已存在；请更换 --output-dir 或使用 --overwrite：\n" + rendered
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    input_path = args.input.expanduser().resolve()
    output_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir
        else input_path.parent / f"{input_path.stem}_analysis"
    )

    issues: list[dict[str, Any]] = []
    try:
        input_sha256 = sha256_file(input_path)
        records, raw_record_count = load_submissions(input_path, issues)
    except (FileNotFoundError, PermissionError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2

    duplicates = mark_duplicates(records, args.dedupe, issues)
    raw_responses = flatten_and_validate(records, issues)
    analyzed_responses = [
        response for response in raw_responses
        if response["included"] and response["valid_for_analysis"]
    ]

    strict_errors = [issue for issue in issues if issue["severity"] == "error"]
    if args.strict and strict_errors:
        print(
            f"严格模式失败：发现 {len(strict_errors)} 个错误。"
            "请不加 --strict 运行以导出 quality_issues.csv。",
            file=sys.stderr,
        )
        for issue in strict_errors[:10]:
            print(
                f"  record={issue['source_record']} code={issue['code']} {issue['message']}",
                file=sys.stderr,
            )
        return 2

    if not analyzed_responses:
        print("错误：没有可分析的样本评价。", file=sys.stderr)
        return 2

    sample_rows = build_sample_rows(analyzed_responses)
    group_rows = build_group_rows(analyzed_responses, sample_rows)
    overall_option_rows = option_rows(analyzed_responses)
    overall_original = original_choice_stats(analyzed_responses)
    cross_tabs = [
        *cross_tab(
            analyzed_responses, "stealth_by_attack",
            "imageStealthJudgment", "attackEffectivenessJudgment",
        ),
        *cross_tab(
            analyzed_responses, "stealth_by_confidence",
            "imageStealthJudgment", "imageStealthConfidence",
        ),
        *cross_tab(
            analyzed_responses, "attack_by_confidence",
            "attackEffectivenessJudgment", "attackEffectivenessConfidence",
        ),
    ]
    overview = build_overview(
        raw_record_count, records, raw_responses, analyzed_responses,
    )
    durations = duration_summary(records)
    result_modes: Counter[str] = Counter(
        str(response["result_mode"]) for response in analyzed_responses
    )

    issue_severity_counts = Counter(str(issue["severity"]) for issue in issues)
    issue_code_counts = Counter(str(issue["code"]) for issue in issues)
    analysis = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "input": {
            "path": str(input_path),
            "sha256": input_sha256,
        },
        "configuration": {
            "dedupe": args.dedupe,
            "strict": args.strict,
        },
        "overview": overview,
        "timing": durations,
        "data_quality": {
            "issue_count": len(issues),
            "severity_counts": dict(sorted(issue_severity_counts.items())),
            "issue_code_counts": dict(sorted(issue_code_counts.items())),
            "duplicate_audit_count": len(duplicates),
            "result_mode_counts": dict(sorted(result_modes.items())),
        },
        "overall": {
            "option_distributions": {
                field: distribution(analyzed_responses, field)
                for field in OPTION_SPECS
            },
            "original_identification": overall_original,
            "cross_tabs": cross_tabs,
        },
        "legacy": legacy_summary(analyzed_responses),
        "groups": group_rows,
        "samples": sample_rows,
    }

    try:
        output_paths = ensure_output_paths(output_dir, args.overwrite)
        output_paths["analysis"].write_text(
            json.dumps(analysis, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        write_csv(output_paths["overall"], overall_option_rows)
        write_csv(output_paths["groups"], group_rows)
        write_csv(output_paths["samples"], sample_rows)
        write_csv(
            output_paths["responses"],
            [
                {
                    key: value for key, value in response.items()
                    if key not in {"included", "valid_for_analysis", "exclusion_reason"}
                }
                for response in analyzed_responses
            ],
        )
        write_csv(output_paths["cross_tabs"], cross_tabs)
        write_csv(output_paths["issues"], issues, ISSUE_FIELDS)
        write_csv(output_paths["duplicates"], duplicates, DUPLICATE_FIELDS)
        report = render_report(
            input_path, input_sha256, args.dedupe, overview,
            overall_option_rows, overall_original, cross_tabs, group_rows,
            sample_rows, issues, duplicates, durations, result_modes,
            args.top_disputed,
        )
        output_paths["report"].write_text(report, encoding="utf-8")
    except (FileExistsError, PermissionError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2

    print(f"分析完成：{input_path}")
    print(
        f"提交 {overview['raw_record_count']} -> {overview['analyzed_submission_count']}；"
        f"样本评价 {overview['raw_item_response_count']} -> {overview['analyzed_item_response_count']}；"
        f"唯一样本 {overview['unique_sample_id_count']}。"
    )
    print(
        f"主观原图识别准确率：{format_percent(overall_original['accuracy_percent'])} "
        f"({overall_original['correct_n']}/{overall_original['answered_n']})"
    )
    print(f"输出目录：{output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
