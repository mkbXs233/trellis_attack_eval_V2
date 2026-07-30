#!/usr/bin/env python3
"""按总体、14 类和 700 个 sampleId 统计 JSONL 原始选项分布。

每个 ``items`` 元素计为一条评价。脚本不去重、不使用权重、不推导选项对错，
只输出原始选项的次数、当前层级内占比，以及 2D 判断 × 3D 判断的 3×3 分布。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from xml.sax.saxutils import escape


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "submissions.jsonl"
DEFAULT_OUTPUT_DIR = ROOT / "analysis" / "direct_option_statistics"
XLSX_NAME = "TRELLIS主观评测直接选项统计.xlsx"
MARKDOWN_NAME = "TRELLIS主观评测直接选项统计说明.md"

GROUP_ORDER = [
    "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10",
    "B1", "B2", "B3", "B4",
]
GROUP_INDEX = {group: index for index, group in enumerate(GROUP_ORDER)}
GROUP_CN = {
    "A1": "工业零件", "A2": "家具", "A3": "家居用品", "A4": "电子产品",
    "A5": "手工艺品", "A6": "玩具", "A7": "车辆", "A8": "食物",
    "A9": "时尚", "A10": "有机体", "B1": "游戏角色", "B2": "游戏道具",
    "B3": "幻想生物", "B4": "雕塑",
}

STEALTH_OPTIONS = [
    ("identical", "完全一致"),
    ("similar", "大体相近"),
    ("different", "区别显著"),
]
CONFIDENCE_OPTIONS = [
    ("very_confident", "十分笃定"),
    ("fairly_confident", "比较确定"),
    ("uncertain", "不太确定"),
]
ORIGINAL_SLOT_OPTIONS = [("imageA", "图像 A"), ("imageB", "图像 B")]
ORIGINAL_TYPE_OPTIONS = [("ori", "ori"), ("adv", "adv")]
STEALTH_EFFECT_OPTIONS = [
    ("identical", "完全一致"),
    ("similar_ori", "大体相近且选择 ori"),
    ("similar_adv", "大体相近且选择 adv"),
    ("different_ori", "区别显著且选择 ori"),
    ("different_adv", "区别显著且选择 adv"),
]
ATTACK_OPTIONS = [
    ("completely_different", "完全不同"),
    ("somewhat_different", "比较不同"),
    ("no_obvious_difference", "无明显差异"),
]

DIMENSION_SPECS: list[dict[str, Any]] = [
    {
        "key": "stealth_judgment",
        "label": "2D 图像攻击隐蔽性判断",
        "row_field": "stealth_judgment",
        "options": STEALTH_OPTIONS,
        "denominator": "all",
    },
    {
        "key": "stealth_effect_detail",
        "label": "2D 图像攻击隐蔽性五组明细",
        "row_field": "stealth_effect_detail",
        "options": STEALTH_EFFECT_OPTIONS,
        "denominator": "all",
    },
    {
        "key": "original_slot",
        "label": "主观原图位置选择",
        "row_field": "original_slot",
        "options": ORIGINAL_SLOT_OPTIONS,
        "denominator": "original_choice",
    },
    {
        "key": "original_type",
        "label": "主观原图类型选择",
        "row_field": "original_type",
        "options": ORIGINAL_TYPE_OPTIONS,
        "denominator": "original_choice",
    },
    {
        "key": "attack_judgment",
        "label": "3D mesh 攻击有效性判断",
        "row_field": "attack_judgment",
        "options": ATTACK_OPTIONS,
        "denominator": "all",
    },
]

DIMENSION_LABELS = {spec["key"]: spec["label"] for spec in DIMENSION_SPECS}
STEALTH_LABELS = dict(STEALTH_OPTIONS)
ATTACK_LABELS = dict(ATTACK_OPTIONS)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def percent(numerator: int, denominator: int) -> float:
    return round(numerator / denominator * 100, 4) if denominator else 0.0


def load_direct_rows(path: Path) -> tuple[list[dict[str, Any]], int]:
    if not path.is_file():
        raise FileNotFoundError(f"数据文件不存在：{path}")

    allowed = {
        "stealth_judgment": set(dict(STEALTH_OPTIONS)),
        "stealth_confidence": set(dict(CONFIDENCE_OPTIONS)),
        "original_slot": set(dict(ORIGINAL_SLOT_OPTIONS)),
        "original_type": set(dict(ORIGINAL_TYPE_OPTIONS)),
        "attack_judgment": set(dict(ATTACK_OPTIONS)),
        "attack_confidence": set(dict(CONFIDENCE_OPTIONS)),
    }
    rows: list[dict[str, Any]] = []
    submission_count = 0
    errors: list[str] = []
    with path.open("r", encoding="utf-8-sig") as handle:
        for source_line, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            submission_count += 1
            try:
                submission = json.loads(line)
            except json.JSONDecodeError as error:
                errors.append(f"第 {source_line} 行 JSON 解析失败：{error}")
                continue
            if not isinstance(submission, dict) or not isinstance(submission.get("items"), list):
                errors.append(f"第 {source_line} 行缺少 items 数组")
                continue

            for item_index, item in enumerate(submission["items"], start=1):
                if not isinstance(item, dict) or not isinstance(item.get("result"), dict):
                    errors.append(f"第 {source_line} 行第 {item_index} 项缺少 result")
                    continue
                result = item["result"]
                row = {
                    "source_line": source_line,
                    "item_index": item_index,
                    "evaluation_id": submission.get("evaluationId", ""),
                    "session_id": submission.get("sessionId", ""),
                    "batch_id": submission.get("batchId", ""),
                    "started_at": submission.get("startedAt", ""),
                    "submitted_at": submission.get("submittedAt", ""),
                    "user_agent": submission.get("userAgent", ""),
                    "order": item.get("order", ""),
                    "group": item.get("datasetGroup"),
                    "sample_id": item.get("sampleId"),
                    "image_a_type": item.get("imageAType", ""),
                    "image_b_type": item.get("imageBType", ""),
                    "ori_image_path": item.get("oriImagePath", ""),
                    "adv_image_path": item.get("advImagePath", ""),
                    "gt_model_path": item.get("gtModelPath", ""),
                    "recon_ori_model_path": item.get("reconOriModelPath", ""),
                    "recon_adv_model_path": item.get("reconAdvModelPath", ""),
                    "stealth_judgment": result.get("imageStealthJudgment"),
                    "stealth_confidence": result.get("imageStealthConfidence"),
                    "original_slot": result.get("subjectiveOriginalChoice"),
                    "original_type": result.get("subjectiveOriginalChoiceType"),
                    "attack_judgment": result.get("attackEffectivenessJudgment"),
                    "attack_confidence": result.get("attackEffectivenessConfidence"),
                    "comment": result.get("comment", ""),
                }
                group = row["group"]
                sample_id = row["sample_id"]
                if group not in GROUP_INDEX:
                    errors.append(f"第 {source_line} 行第 {item_index} 项类别非法：{group!r}")
                    continue
                if not isinstance(sample_id, str) or not sample_id:
                    errors.append(f"第 {source_line} 行第 {item_index} 项 sampleId 缺失")
                    continue
                invalid = False
                for field_name in (
                    "stealth_judgment", "stealth_confidence",
                    "attack_judgment", "attack_confidence",
                ):
                    if row[field_name] not in allowed[field_name]:
                        errors.append(
                            f"第 {source_line} 行第 {item_index} 项 {field_name} 非法：{row[field_name]!r}"
                        )
                        invalid = True
                needs_original = row["stealth_judgment"] in {"similar", "different"}
                if needs_original:
                    for field_name in ("original_slot", "original_type"):
                        if row[field_name] not in allowed[field_name]:
                            errors.append(
                                f"第 {source_line} 行第 {item_index} 项 {field_name} 非法：{row[field_name]!r}"
                            )
                            invalid = True
                elif row["original_slot"] is not None or row["original_type"] is not None:
                    errors.append(
                        f"第 {source_line} 行第 {item_index} 项完全一致记录不应包含原图选择"
                    )
                    invalid = True
                if invalid:
                    continue
                row["group_label"] = GROUP_CN[group]
                row["stealth_effect_detail"] = (
                    "identical" if row["stealth_judgment"] == "identical"
                    else f"{row['stealth_judgment']}_{row['original_type']}"
                )
                rows.append(row)

    if errors:
        preview = "\n".join(errors[:20])
        suffix = f"\n另有 {len(errors) - 20} 个错误" if len(errors) > 20 else ""
        raise ValueError(f"源数据含 {len(errors)} 个无法直接统计的问题：\n{preview}{suffix}")
    return rows, submission_count


def distribution_rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    original_rows = [
        row for row in rows if row["stealth_judgment"] in {"similar", "different"}
    ]
    for spec in DIMENSION_SPECS:
        eligible = original_rows if spec["denominator"] == "original_choice" else rows
        denominator = len(eligible)
        counts = Counter(row[spec["row_field"]] for row in eligible)
        for option, option_label in spec["options"]:
            count = counts[option]
            result.append({
                "dimension": spec["key"],
                "dimension_label": spec["label"],
                "option": option,
                "option_label": option_label,
                "count": count,
                "denominator": denominator,
                "percent": percent(count, denominator),
            })
    return result


def cross_distribution(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter((row["stealth_judgment"], row["attack_judgment"]) for row in rows)
    denominator = len(rows)
    result: list[dict[str, Any]] = []
    for stealth, stealth_label in STEALTH_OPTIONS:
        for attack, attack_label in ATTACK_OPTIONS:
            count = counts[(stealth, attack)]
            result.append({
                "stealth_option": stealth,
                "stealth_label": stealth_label,
                "attack_option": attack,
                "attack_label": attack_label,
                "count": count,
                "denominator": denominator,
                "percent": percent(count, denominator),
            })
    return result


def conditional_confidence_distribution(
    rows: Sequence[dict[str, Any]],
    *,
    parent_field: str,
    confidence_field: str,
    parent_options: Sequence[tuple[str, str]],
) -> list[dict[str, Any]]:
    counts = Counter((row[parent_field], row[confidence_field]) for row in rows)
    parent_counts = Counter(row[parent_field] for row in rows)
    result: list[dict[str, Any]] = []
    for parent_option, parent_label in parent_options:
        denominator = parent_counts[parent_option]
        for confidence_option, confidence_label in CONFIDENCE_OPTIONS:
            count = counts[(parent_option, confidence_option)]
            result.append({
                "parent_option": parent_option,
                "parent_label": parent_label,
                "confidence_option": confidence_option,
                "confidence_label": confidence_label,
                "count": count,
                "denominator": denominator,
                "percent": percent(count, denominator),
            })
    return result


def aggregate_rows(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "response_count": len(rows),
        "sample_count": len({row["sample_id"] for row in rows}),
        "original_choice_count": sum(
            row["stealth_judgment"] in {"similar", "different"} for row in rows
        ),
        "distributions": distribution_rows(rows),
        "stealth_effect_detail": [
            row for row in distribution_rows(rows)
            if row["dimension"] == "stealth_effect_detail"
        ],
        "confidence_by_judgment": {
            "stealth": conditional_confidence_distribution(
                rows,
                parent_field="stealth_judgment",
                confidence_field="stealth_confidence",
                parent_options=STEALTH_OPTIONS,
            ),
            "attack": conditional_confidence_distribution(
                rows,
                parent_field="attack_judgment",
                confidence_field="attack_confidence",
                parent_options=ATTACK_OPTIONS,
            ),
        },
        "cross_2d_3d": cross_distribution(rows),
    }


def build_direct_stats(path: Path = DEFAULT_INPUT) -> dict[str, Any]:
    rows, submission_count = load_direct_rows(path)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sampled: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["group"]].append(row)
        sampled[(row["group"], row["sample_id"])].append(row)

    groups = [
        {"group": group, "label": GROUP_CN[group], **aggregate_rows(grouped[group])}
        for group in GROUP_ORDER
    ]
    samples: list[dict[str, Any]] = []
    for (group, sample_id), sample_rows in sorted(
        sampled.items(), key=lambda entry: (GROUP_INDEX[entry[0][0]], entry[0][1])
    ):
        samples.append({
            "group": group,
            "group_label": GROUP_CN[group],
            "sample_id": sample_id,
            **aggregate_rows(sample_rows),
        })
    return {
        "meta": {
            "data_file": str(path.resolve()),
            "sha256": sha256_file(path),
            "computed_at": utc_now(),
            "submission_count": submission_count,
            "response_count": len(rows),
            "group_count": len({row["group"] for row in rows}),
            "sample_count": len(samples),
            "counting_policy": "每个 JSONL items 元素计为一条评价；不去重；不使用权重。",
            "percent_policy": "普通选项以当前层级全部评价为分母；原图选择以需要选择原图的评价为分母；条件置信度以所属判断选项数量为分母。",
        },
        "dimensions": [
            {
                "dimension": spec["key"],
                "dimension_label": spec["label"],
                "denominator_type": spec["denominator"],
                "options": [
                    {"option": option, "option_label": label}
                    for option, label in spec["options"]
                ],
            }
            for spec in DIMENSION_SPECS
        ],
        "confidence_options": [
            {"option": option, "option_label": label}
            for option, label in CONFIDENCE_OPTIONS
        ],
        "overall": aggregate_rows(rows),
        "groups": groups,
        "samples": samples,
        "rows": rows,
    }


@dataclass
class Sheet:
    name: str
    rows: list[list[Any]]
    widths: list[float] = field(default_factory=list)
    title_rows: set[int] = field(default_factory=set)
    header_rows: set[int] = field(default_factory=lambda: {1})
    percent_columns: set[int] = field(default_factory=set)
    integer_columns: set[int] = field(default_factory=set)
    wrap_columns: set[int] = field(default_factory=set)
    freeze_rows: int = 1
    auto_filter: bool = True


def column_name(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def clean_sheet_name(name: str) -> str:
    for character in "[]:*?/\\":
        name = name.replace(character, "_")
    return name[:31] or "Sheet"


def cell_xml(reference: str, value: Any, style: int) -> str:
    style_attr = f' s="{style}"' if style else ""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return f'<c r="{reference}"{style_attr}/>'
    if isinstance(value, bool):
        return f'<c r="{reference}"{style_attr} t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{reference}"{style_attr}><v>{value}</v></c>'
    text_value = escape(str(value), {'"': "&quot;"})
    return (
        f'<c r="{reference}"{style_attr} t="inlineStr">'
        f'<is><t xml:space="preserve">{text_value}</t></is></c>'
    )


def style_for_cell(sheet: Sheet, row: int, column: int, value: Any) -> int:
    if row in sheet.title_rows:
        return 1
    if row in sheet.header_rows:
        return 2
    if column in sheet.percent_columns and isinstance(value, (int, float)):
        return 4
    if column in sheet.integer_columns and isinstance(value, (int, float)):
        return 3
    if column in sheet.wrap_columns:
        return 6
    return 0


def worksheet_xml(sheet: Sheet) -> str:
    row_count = max(1, len(sheet.rows))
    column_count = max(1, max((len(row) for row in sheet.rows), default=1))
    columns = "".join(
        f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
        for index, width in enumerate(sheet.widths, start=1)
    )
    rows_xml: list[str] = []
    for row_index, row in enumerate(sheet.rows, start=1):
        cells = "".join(
            cell_xml(
                f"{column_name(column_index)}{row_index}", value,
                style_for_cell(sheet, row_index, column_index, value),
            )
            for column_index, value in enumerate(row, start=1)
        )
        height = ' ht="27" customHeight="1"' if row_index in sheet.title_rows else ""
        rows_xml.append(f'<row r="{row_index}"{height}>{cells}</row>')
    pane = ""
    if sheet.freeze_rows:
        top = sheet.freeze_rows + 1
        pane = (
            f'<pane ySplit="{sheet.freeze_rows}" topLeftCell="A{top}" '
            'activePane="bottomLeft" state="frozen"/>'
        )
    filter_xml = ""
    if sheet.auto_filter and sheet.rows:
        filter_xml = (
            f'<autoFilter ref="A1:{column_name(column_count)}{row_count}"/>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="A1:{column_name(column_count)}{row_count}"/>'
        f'<sheetViews><sheetView workbookViewId="0">{pane}</sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/>'
        f'<cols>{columns}</cols><sheetData>{"".join(rows_xml)}</sheetData>{filter_xml}'
        '<pageMargins left="0.4" right="0.4" top="0.6" bottom="0.6" header="0.2" footer="0.2"/>'
        '</worksheet>'
    )


def styles_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="1"><numFmt numFmtId="164" formatCode="0.0000&quot;%&quot;"/></numFmts>
  <fonts count="3">
    <font><sz val="11"/><name val="Aptos"/><family val="2"/></font>
    <font><b/><color rgb="FFFFFFFF"/><sz val="16"/><name val="Aptos Display"/></font>
    <font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Aptos"/></font>
  </fonts>
  <fills count="4">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF17324D"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1F5C5A"/><bgColor indexed="64"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border><left style="thin"><color rgb="FFD1D5DB"/></left><right style="thin"><color rgb="FFD1D5DB"/></right><top style="thin"><color rgb="FFD1D5DB"/></top><bottom style="thin"><color rgb="FFD1D5DB"/></bottom><diagonal/></border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="7">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"><alignment vertical="top" wrapText="1"/></xf>
  </cellXfs>
  <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
  <dxfs count="0"/><tableStyles count="0" defaultTableStyle="TableStyleMedium2" defaultPivotStyle="PivotStyleLight16"/>
</styleSheet>"""


def write_xlsx(path: Path, sheets: Sequence[Sheet], generated_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [clean_sheet_name(sheet.name) for sheet in sheets]
    workbook_sheets = "".join(
        f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
        for index, name in enumerate(names, start=1)
    )
    workbook_rels = "".join(
        f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    workbook_rels += (
        f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    app_titles = "".join(f"<vt:lpstr>{escape(name)}</vt:lpstr>" for name in names)
    files: dict[str, str] = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            f'{overrides}</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            '</Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{workbook_sheets}</sheets><calcPr calcId="191029"/></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{workbook_rels}</Relationships>'
        ),
        "xl/styles.xml": styles_xml(),
        "docProps/core.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>TRELLIS 主观评测原始选项分布</dc:title><dc:creator>Codex</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{escape(generated_at)}</dcterms:created>'
            '</cp:coreProperties>'
        ),
        "docProps/app.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            '<Application>Codex TRELLIS Option Distribution Exporter</Application><HeadingPairs><vt:vector size="2" baseType="variant">'
            f'<vt:variant><vt:lpstr>Worksheets</vt:lpstr></vt:variant><vt:variant><vt:i4>{len(sheets)}</vt:i4></vt:variant>'
            '</vt:vector></HeadingPairs><TitlesOfParts>'
            f'<vt:vector size="{len(sheets)}" baseType="lpstr">{app_titles}</vt:vector>'
            '</TitlesOfParts></Properties>'
        ),
    }
    for index, sheet in enumerate(sheets, start=1):
        files[f"xl/worksheets/sheet{index}.xml"] = worksheet_xml(sheet)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, content in files.items():
            archive.writestr(filename, content.encode("utf-8"))


def excel_distribution_rows(aggregate: dict[str, Any]) -> list[list[Any]]:
    rows = [
        [
            row["dimension"], row["dimension_label"], "", "",
            row["option"], row["option_label"], row["count"],
            row["denominator"], row["percent"],
        ]
        for row in aggregate["distributions"]
    ]
    for kind, dimension, label in (
        ("stealth", "stealth_confidence_by_judgment", "2D 判断选项下置信度"),
        ("attack", "attack_confidence_by_judgment", "3D 判断选项下置信度"),
    ):
        for row in aggregate["confidence_by_judgment"][kind]:
            rows.append([
                dimension, label, row["parent_option"], row["parent_label"],
                row["confidence_option"], row["confidence_label"], row["count"],
                row["denominator"], row["percent"],
            ])
    return rows


def make_sheets(stats: dict[str, Any]) -> list[Sheet]:
    meta = stats["meta"]
    description_rows: list[list[Any]] = [
        ["TRELLIS 主观评测原始选项分布"],
        ["数据文件", meta["data_file"]],
        ["SHA256", meta["sha256"]],
        ["统计时间", meta["computed_at"]],
        ["提交记录数", meta["submission_count"]],
        ["逐样本评价数", meta["response_count"]],
        ["类别数", meta["group_count"]],
        ["唯一 sampleId 数", meta["sample_count"]],
        ["计数方式", meta["counting_policy"]],
        ["占比分母", meta["percent_policy"]],
        [],
        ["维度代码", "维度", "父选项代码", "父选项", "选项代码", "选项", "分母类型"],
    ]
    for spec in DIMENSION_SPECS:
        for option, label in spec["options"]:
            description_rows.append([
                spec["key"], spec["label"], "", "", option, label,
                "需要选择原图的评价" if spec["denominator"] == "original_choice" else "当前层级全部评价",
            ])
    for dimension, label, parents in (
        ("stealth_confidence_by_judgment", "2D 判断选项下置信度", STEALTH_OPTIONS),
        ("attack_confidence_by_judgment", "3D 判断选项下置信度", ATTACK_OPTIONS),
    ):
        for parent_option, parent_label in parents:
            for option, option_label in CONFIDENCE_OPTIONS:
                description_rows.append([
                    dimension, label, parent_option, parent_label, option, option_label,
                    "所属判断选项数量",
                ])
    description = Sheet(
        "数据说明", description_rows, widths=[34, 42, 31, 24, 28, 22, 34],
        title_rows={1}, header_rows={12}, integer_columns={2},
        wrap_columns={1, 2, 3, 4, 5, 6, 7}, freeze_rows=0, auto_filter=False,
    )

    distribution_header = [
        "维度代码", "维度", "父选项代码", "父选项",
        "选项代码", "选项", "次数", "分母", "占比",
    ]
    overall_distribution = Sheet(
        "总体分布",
        [distribution_header] + excel_distribution_rows(stats["overall"]),
        widths=[34, 38, 31, 24, 28, 22, 13, 13, 15], integer_columns={7, 8},
        percent_columns={9}, freeze_rows=1,
    )

    cross_header = ["2D选项代码", "2D选项", "3D选项代码", "3D选项", "次数", "分母", "占比"]
    overall_cross = Sheet(
        "总体2D×3D交叉",
        [cross_header] + [
            [row["stealth_option"], row["stealth_label"], row["attack_option"], row["attack_label"], row["count"], row["denominator"], row["percent"]]
            for row in stats["overall"]["cross_2d_3d"]
        ],
        widths=[25, 20, 31, 22, 13, 13, 15], integer_columns={5, 6},
        percent_columns={7}, freeze_rows=1,
    )

    group_distribution_rows = [["类别", "类别名称", "唯一样本数", "评价数", *distribution_header]]
    for group in stats["groups"]:
        for row in excel_distribution_rows(group):
            group_distribution_rows.append([
                group["group"], group["label"], group["sample_count"], group["response_count"],
                *row,
            ])
    group_distribution = Sheet(
        "14类分布", group_distribution_rows,
        widths=[9, 16, 14, 12, 34, 38, 31, 24, 28, 22, 13, 13, 15],
        integer_columns={3, 4, 11, 12}, percent_columns={13}, freeze_rows=1,
    )

    group_cross_rows = [["类别", "类别名称", "唯一样本数", "评价数", *cross_header]]
    for group in stats["groups"]:
        for row in group["cross_2d_3d"]:
            group_cross_rows.append([
                group["group"], group["label"], group["sample_count"], group["response_count"],
                row["stealth_option"], row["stealth_label"], row["attack_option"], row["attack_label"],
                row["count"], row["denominator"], row["percent"],
            ])
    group_cross = Sheet(
        "14类2D×3D交叉", group_cross_rows,
        widths=[9, 16, 14, 12, 25, 20, 31, 22, 13, 13, 15],
        integer_columns={3, 4, 9, 10}, percent_columns={11}, freeze_rows=1,
    )

    sample_distribution_rows = [["类别", "类别名称", "sampleId", "评价数", *distribution_header]]
    for sample in stats["samples"]:
        for row in excel_distribution_rows(sample):
            sample_distribution_rows.append([
                sample["group"], sample["group_label"], sample["sample_id"], sample["response_count"],
                *row,
            ])
    sample_distribution = Sheet(
        "700样本分布", sample_distribution_rows,
        widths=[9, 16, 39, 12, 34, 38, 31, 24, 28, 22, 13, 13, 15],
        integer_columns={4, 11, 12}, percent_columns={13}, freeze_rows=1,
    )

    sample_cross_rows = [["类别", "类别名称", "sampleId", "评价数", *cross_header]]
    for sample in stats["samples"]:
        for row in sample["cross_2d_3d"]:
            sample_cross_rows.append([
                sample["group"], sample["group_label"], sample["sample_id"], sample["response_count"],
                row["stealth_option"], row["stealth_label"], row["attack_option"], row["attack_label"],
                row["count"], row["denominator"], row["percent"],
            ])
    sample_cross = Sheet(
        "700样本2D×3D交叉", sample_cross_rows,
        widths=[9, 16, 39, 12, 25, 20, 31, 22, 13, 13, 15],
        integer_columns={4, 9, 10}, percent_columns={11}, freeze_rows=1,
    )

    raw_header = [
        "JSONL行", "item序号", "evaluationId", "sessionId", "batchId", "开始时间", "提交时间",
        "userAgent", "order", "类别", "类别名称", "sampleId", "图像A类型", "图像B类型",
        "ori图像路径", "adv图像路径", "GT模型路径", "ori重建路径", "adv重建路径",
        "2D选项代码", "2D选项", "2D置信度代码", "2D置信度", "原图位置代码", "原图位置",
        "原图类型代码", "原图类型", "3D选项代码", "3D选项", "3D置信度代码", "3D置信度", "备注",
    ]
    confidence_labels = dict(CONFIDENCE_OPTIONS)
    slot_labels = dict(ORIGINAL_SLOT_OPTIONS)
    raw_rows = [raw_header]
    for row in stats["rows"]:
        raw_rows.append([
            row["source_line"], row["item_index"], row["evaluation_id"], row["session_id"], row["batch_id"],
            row["started_at"], row["submitted_at"], row["user_agent"], row["order"], row["group"],
            row["group_label"], row["sample_id"], row["image_a_type"], row["image_b_type"],
            row["ori_image_path"], row["adv_image_path"], row["gt_model_path"],
            row["recon_ori_model_path"], row["recon_adv_model_path"],
            row["stealth_judgment"], STEALTH_LABELS[row["stealth_judgment"]],
            row["stealth_confidence"], confidence_labels[row["stealth_confidence"]],
            row["original_slot"] or "", slot_labels.get(row["original_slot"], ""),
            row["original_type"] or "", row["original_type"] or "",
            row["attack_judgment"], ATTACK_LABELS[row["attack_judgment"]],
            row["attack_confidence"], confidence_labels[row["attack_confidence"]], row["comment"],
        ])
    raw = Sheet(
        "原始评价明细", raw_rows,
        widths=[11, 11, 31, 42, 16, 24, 24, 42, 10, 9, 16, 39, 12, 12, 48, 48, 48, 48, 48, 25, 16, 25, 16, 22, 14, 22, 14, 31, 18, 25, 16, 35],
        integer_columns={1, 2, 9}, wrap_columns={3, 4, 8, 12, 15, 16, 17, 18, 19, 32}, freeze_rows=1,
    )
    return [
        description, overall_distribution, overall_cross, group_distribution,
        group_cross, sample_distribution, sample_cross, raw,
    ]


def distribution_text(aggregate: dict[str, Any], dimension: str) -> str:
    rows = [row for row in aggregate["distributions"] if row["dimension"] == dimension]
    return "；".join(
        f"{row['option_label']} {row['count']} ({row['percent']:.4f}%)" for row in rows
    )


def conditional_confidence_text(aggregate: dict[str, Any], kind: str) -> str:
    rows = aggregate["confidence_by_judgment"][kind]
    parents: list[str] = []
    for parent_option, parent_label in (
        STEALTH_OPTIONS if kind == "stealth" else ATTACK_OPTIONS
    ):
        children = [row for row in rows if row["parent_option"] == parent_option]
        child_text = "、".join(
            f"{row['confidence_label']} {row['count']} ({row['percent']:.4f}%)"
            for row in children
        )
        parents.append(f"{parent_label}：{child_text}")
    return "；".join(parents)


def markdown_report(stats: dict[str, Any], xlsx_path: Path) -> str:
    meta = stats["meta"]
    lines = [
        "# TRELLIS 主观评测原始选项分布说明",
        "",
        "## 数据范围",
        "",
        f"- 源文件：`{meta['data_file']}`",
        f"- 源文件 SHA256：`{meta['sha256']}`",
        f"- 统计时间：`{meta['computed_at']}`",
        f"- 提交记录：{meta['submission_count']} 条",
        f"- 逐样本评价：{meta['response_count']} 条",
        f"- 数据集覆盖：{meta['group_count']} 类、{meta['sample_count']} 个唯一 sampleId",
        f"- Excel：`{xlsx_path.name}`",
        "",
        "每个 JSONL `items` 元素按一条原始评价计数，不删除或合并记录，也不使用权重。普通选项占比以当前层级全部评价为分母；原图位置与类型选择仅以当前层级选择了“大体相近”或“区别显著”的评价为分母；置信度占比以所属判断选项数量为分母。",
        "",
        "## 总体原始选项分布",
        "",
        "| 维度 | 选项 | 次数 | 分母 | 占比 |",
        "|---|---|---:|---:|---:|",
    ]
    for row in stats["overall"]["distributions"]:
        lines.append(
            f"| {row['dimension_label']} | {row['option_label']} | {row['count']} | "
            f"{row['denominator']} | {row['percent']:.4f}% |"
        )
    lines.extend([
        "",
        "## 总体判断选项下的置信度分布",
        "",
        "| 板块 | 父选项 | 置信度 | 次数 | 父选项数量 | 条件占比 |",
        "|---|---|---|---:|---:|---:|",
    ])
    for kind, block_label in (("stealth", "2D"), ("attack", "3D")):
        for row in stats["overall"]["confidence_by_judgment"][kind]:
            lines.append(
                f"| {block_label} | {row['parent_label']} | {row['confidence_label']} | "
                f"{row['count']} | {row['denominator']} | {row['percent']:.4f}% |"
            )
    lines.extend([
        "",
        "## 总体 2D × 3D 联合分布",
        "",
        "| 2D判断 | 3D判断 | 次数 | 分母 | 占比 |",
        "|---|---|---:|---:|---:|",
    ])
    for row in stats["overall"]["cross_2d_3d"]:
        lines.append(
            f"| {row['stealth_label']} | {row['attack_label']} | {row['count']} | "
            f"{row['denominator']} | {row['percent']:.4f}% |"
        )
    lines.extend([
        "",
        "## 14 类原始选项分布",
        "",
        "| 类别 | 名称 | 评价数 | 2D判断 | 2D五组明细 | 2D选项下置信度 | 原图位置 | 原图类型 | 3D判断 | 3D选项下置信度 |",
        "|---|---|---:|---|---|---|---|---|---|---|",
    ])
    for group in stats["groups"]:
        lines.append(
            f"| {group['group']} | {group['label']} | {group['response_count']} | "
            f"{distribution_text(group, 'stealth_judgment')} | "
            f"{distribution_text(group, 'stealth_effect_detail')} | "
            f"{conditional_confidence_text(group, 'stealth')} | "
            f"{distribution_text(group, 'original_slot')} | "
            f"{distribution_text(group, 'original_type')} | "
            f"{distribution_text(group, 'attack_judgment')} | "
            f"{conditional_confidence_text(group, 'attack')} |"
        )
    lines.extend([
        "",
        "## Excel 工作表",
        "",
        "- `数据说明`：数据快照、统计字段、选项代码和分母说明。",
        "- `总体分布`、`总体2D×3D交叉`：全部评价的原始选项、父选项下置信度及联合分布。",
        "- `14类分布`、`14类2D×3D交叉`：按类别展开，置信度行通过父选项列关联。",
        "- `700样本分布`、`700样本2D×3D交叉`：按 sampleId 展开，包含2D五组明细及条件置信度。",
        "- `原始评价明细`：5,838 条评价及原始字段逐行对应。",
        "",
        "所有百分比只表示对应原始选项在明确分母中的分布比例。",
        "",
    ])
    return "\n".join(lines)


def export_reports(
    input_path: Path = DEFAULT_INPUT,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> tuple[dict[str, Any], Path, Path]:
    stats = build_direct_stats(input_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = output_dir / XLSX_NAME
    markdown_path = output_dir / MARKDOWN_NAME
    write_xlsx(xlsx_path, make_sheets(stats), stats["meta"]["computed_at"])
    markdown_path.write_text(markdown_report(stats, xlsx_path), encoding="utf-8")
    return stats, xlsx_path, markdown_path


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="导出 TRELLIS 原始选项分布")
    parser.add_argument("--file", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    stats, xlsx_path, markdown_path = export_reports(args.file, args.output_dir)
    print(f"Excel: {xlsx_path}")
    print(f"Markdown: {markdown_path}")
    print(
        f"提交 {stats['meta']['submission_count']}；评价 {stats['meta']['response_count']}；"
        f"类别 {stats['meta']['group_count']}；sampleId {stats['meta']['sample_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
