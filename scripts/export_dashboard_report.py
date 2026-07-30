#!/usr/bin/env python3
"""按看板同口径导出 TRELLIS 主观评测 Excel 与 Markdown 报告。

仅使用 Python 标准库写入 Office Open XML，避免额外安装 Excel 依赖。
"""

from __future__ import annotations

import argparse
import hashlib
import math
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from xml.sax.saxutils import escape

try:
    from .analyze_submissions import GROUP_ORDER, SUCCESS_METRIC_KEYS
    from .dashboard_server import DEFAULT_DATA_FILE, GROUP_CN, build_dashboard_stats
except ImportError:
    from analyze_submissions import GROUP_ORDER, SUCCESS_METRIC_KEYS
    from dashboard_server import DEFAULT_DATA_FILE, GROUP_CN, build_dashboard_stats


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "analysis" / "subjective_evaluation"
DEFAULT_XLSX_NAME = "TRELLIS主观评测详细分析.xlsx"
DEFAULT_MD_NAME = "TRELLIS主观评测分类公式与参数说明.md"

METRIC_LABELS = {
    "stealth_strict": "2D严格成功率",
    "stealth_lenient": "2D宽松成功率",
    "stealth_weighted_score": "2D置信加权得分",
    "attack_strict": "3D严格成功率",
    "attack_lenient": "3D宽松成功率",
    "attack_weighted_score": "3D置信加权得分",
    "joint_strict": "严格联合率",
    "joint_lenient": "宽松联合率",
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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
    text = escape(str(value), {'"': "&quot;"})
    return (
        f'<c r="{reference}"{style_attr} t="inlineStr">'
        f'<is><t xml:space="preserve">{text}</t></is></c>'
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
    dimension = f"A1:{column_name(column_count)}{row_count}"
    columns = "".join(
        f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
        for index, width in enumerate(sheet.widths, start=1)
    )
    rows_xml: list[str] = []
    for row_index, row in enumerate(sheet.rows, start=1):
        cells = "".join(
            cell_xml(
                f"{column_name(column_index)}{row_index}",
                value,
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
        filter_xml = f'<autoFilter ref="A1:{column_name(column_count)}{row_count}"/>'
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="{dimension}"/><sheetViews><sheetView workbookViewId="0">{pane}'
        '</sheetView></sheetViews><sheetFormatPr defaultRowHeight="18"/>'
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
    <fill><patternFill patternType="solid"><fgColor rgb="FF0F172A"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A5F"/><bgColor indexed="64"/></patternFill></fill>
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
        f'<Relationship Id="rId{len(sheets) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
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
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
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
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>TRELLIS 主观评测详细分析</dc:title><dc:creator>Codex</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{escape(generated_at)}</dcterms:created>'
            '</cp:coreProperties>'
        ),
        "docProps/app.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            '<Application>Codex TRELLIS Report Exporter</Application><HeadingPairs><vt:vector size="2" baseType="variant">'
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


def confidence_map(sample: dict[str, Any], key: str) -> dict[str, int]:
    return {row["key"]: row["count"] for row in sample[key]}


def make_sheets(stats: dict[str, Any], input_sha256: str) -> list[Sheet]:
    meta = stats["meta"]
    overall = stats["overall"]
    quality = stats["quality"]

    overview_rows: list[list[Any]] = [
        ["TRELLIS 主观评测详细分析", None, None, None, None],
        ["数据文件", meta["data_file"]],
        ["SHA256", input_sha256],
        ["统计计算时间", meta["computed_at"]],
        ["提交数", meta["submission_count"], "有效评价数", meta["valid_rating_count"]],
        ["样本数", meta["sample_count"], "类别数", meta["group_count"]],
        [],
        ["指标", "置信加权宏平均", "置信加权微平均", "未加权宏平均", "未加权微平均"],
    ]
    for key in SUCCESS_METRIC_KEYS:
        overview_rows.append([
            METRIC_LABELS[key], f'{overall["macro"][key]:.4f}%',
            f'{overall["micro"][key]:.4f}%',
            f'{overall["macro_unweighted"][key]:.4f}%',
            f'{overall["micro_unweighted"][key]:.4f}%',
        ])
    overview_rows.extend([
        [],
        ["关键质量项", "数值", "说明"],
        ["完全相同重试", quality["exact_retry_count"], f'{quality["exact_retry_group_count"]}组；未排除'],
        ["原图ori/adv误判", overall["wrong_original_n"], f'大体相近 {overall["wrong_original_by_stealth"]["similar"]}；区别显著 {overall["wrong_original_by_stealth"]["different"]}'],
        ["无效提交", quality["invalid_submission_count"], "不进入分母"],
        ["旧版数字评分", quality["legacy_numeric_rating_count"], "单列，不进入三级指标分母"],
    ])
    overview = Sheet(
        "总体汇总", overview_rows, widths=[28, 24, 24, 24, 24],
        title_rows={1}, header_rows={8, 18},
        integer_columns={2, 4}, wrap_columns={1, 2, 3, 4, 5}, freeze_rows=0,
        auto_filter=False,
    )

    category_header = [
        "类别", "类别名称", "样本数", "评价数", "有效分母", "原图误判数",
    ]
    for prefix in ("宏平均", "微平均", "未加权宏平均", "未加权微平均"):
        category_header.extend(f"{prefix}-{METRIC_LABELS[key]}" for key in SUCCESS_METRIC_KEYS)
    category_rows = [category_header]
    for group in stats["groups"]:
        row: list[Any] = [
            group["group"], group["label"], group["sample_count"],
            group["response_count"], group["valid_n"], group["wrong_original_n"],
        ]
        for field_name in ("macro", "micro", "macro_unweighted", "micro_unweighted"):
            row.extend(group[field_name][key] for key in SUCCESS_METRIC_KEYS)
        category_rows.append(row)
    category_sheet = Sheet(
        "14类统计", category_rows,
        widths=[10, 16, 11, 12, 12, 13] + [18] * (4 * len(SUCCESS_METRIC_KEYS)),
        percent_columns=set(range(7, 7 + 4 * len(SUCCESS_METRIC_KEYS))),
        integer_columns={3, 4, 5, 6}, freeze_rows=1,
    )

    sample_header = [
        "类别", "类别名称", "sampleId", "全部评价数", "有效分母", "排除数",
        "2D-完全一致", "2D-大体相近", "2D-区别显著", "需判断原图数", "原图误判数",
        "2D置信-十分笃定", "2D置信-比较确定", "2D置信-不太确定",
        "3D-完全不同", "3D-比较不同", "3D-无明显差异",
        "3D置信-十分笃定", "3D置信-比较确定", "3D置信-不太确定",
    ]
    sample_header.extend(f"加权-{METRIC_LABELS[key]}" for key in SUCCESS_METRIC_KEYS)
    sample_header.extend(f"未加权-{METRIC_LABELS[key]}" for key in SUCCESS_METRIC_KEYS)
    sample_rows = [sample_header]
    for sample in stats["samples"]:
        stealth_conf = confidence_map(sample, "stealth_confidence")
        attack_conf = confidence_map(sample, "attack_confidence")
        row = [
            sample["group"], sample["group_label"], sample["sample_id"],
            sample["response_count"], sample["valid_n"], sample["excluded_n"],
            sample["stealth_counts"]["identical"], sample["stealth_counts"]["similar"],
            sample["stealth_counts"]["different"], sample["original_choice_eligible_n"],
            sample["wrong_original_n"], stealth_conf.get("very_confident", 0),
            stealth_conf.get("fairly_confident", 0), stealth_conf.get("uncertain", 0),
            sample["attack_counts"]["completely_different"],
            sample["attack_counts"]["somewhat_different"],
            sample["attack_counts"]["no_obvious_difference"],
            attack_conf.get("very_confident", 0), attack_conf.get("fairly_confident", 0),
            attack_conf.get("uncertain", 0),
        ]
        row.extend(sample["metrics"][key] for key in SUCCESS_METRIC_KEYS)
        row.extend(sample["unweighted_metrics"][key] for key in SUCCESS_METRIC_KEYS)
        sample_rows.append(row)
    metric_start = 21
    sample_sheet = Sheet(
        "700样本统计", sample_rows,
        widths=[9, 15, 38] + [13] * 17 + [18] * (2 * len(SUCCESS_METRIC_KEYS)),
        integer_columns=set(range(4, 21)),
        percent_columns=set(range(metric_start, metric_start + 2 * len(SUCCESS_METRIC_KEYS))),
        freeze_rows=1,
    )

    option_rows = [["维度", "选项代码", "中文标签", "数量", "占有效评价比例"]]
    for dimension, field_name in (
        ("2D隐蔽性", "stealth_distribution"),
        ("3D有效性", "attack_distribution"),
        ("2D置信度", "stealth_confidence"),
        ("3D置信度", "attack_confidence"),
    ):
        for row in overall[field_name]:
            option_rows.append([dimension, row["key"], row["label"], row["count"], row["percent"]])
    option_sheet = Sheet(
        "选项与置信分布", option_rows, widths=[16, 28, 30, 14, 20],
        integer_columns={4}, percent_columns={5}, freeze_rows=1,
    )

    cross = overall["cross_table"]
    cross_rows = [["2D ↓ / 3D →"] + [column["label"] for column in cross["columns"]] + ["行合计"]]
    for row in cross["rows"]:
        counts = [cell["count"] for cell in row["cells"]]
        cross_rows.append([row["label"], *counts, sum(counts)])
    column_totals = [
        sum(row["cells"][index]["count"] for row in cross["rows"])
        for index in range(len(cross["columns"]))
    ]
    cross_rows.append(["列合计", *column_totals, cross["valid_n"]])
    cross_sheet = Sheet(
        "3x3交叉表", cross_rows, widths=[28, 24, 24, 24, 14],
        integer_columns={2, 3, 4, 5}, freeze_rows=1,
    )

    quality_rows = [
        ["数据质量项", "数值", "解释"],
        ["完全相同重试数", quality["exact_retry_count"], "保留在统计中，只作提示"],
        ["完全相同重试组数", quality["exact_retry_group_count"], "按内容指纹分组"],
        ["被排除的重试数", quality["exact_retries_excluded"], "当前策略为0"],
        ["无效提交数", quality["invalid_submission_count"], "结构或选项无效的提交"],
        ["无效或排除评价数", quality["invalid_or_excluded_rating_count"], "不进入三级指标分母"],
        ["旧版数字评分数", quality["legacy_numeric_rating_count"], "单列，不进入三级指标分母"],
        ["问题记录总数", quality["issue_count"], "包括info/warning/error"],
        ["样本覆盖最小值", quality["coverage"]["min"], "单样本有效评价数"],
        ["样本覆盖最大值", quality["coverage"]["max"], "单样本有效评价数"],
        ["样本覆盖平均值", quality["coverage"]["mean"], "700样本算术平均"],
        [],
        ["覆盖次数", "样本数", "解释"],
    ]
    for coverage, count in quality["coverage"]["histogram"].items():
        quality_rows.append([int(coverage), count, f"有 {count} 个样本获得 {coverage} 次有效评价"])
    quality_sheet = Sheet(
        "数据质量", quality_rows, widths=[25, 18, 54], header_rows={1, 13},
        integer_columns={1, 2}, wrap_columns={3}, freeze_rows=1, auto_filter=False,
    )

    formula_rows = [["项目", "公式/参数", "解释"]]
    for rule in stats["metric_definitions"]["success_rules"]:
        formula_rows.append([rule["label"], rule["formula"], rule["explanation"]])
    formula_rows.extend([
        [],
        ["置信度权重-十分笃定", 1.0, "very_confident"],
        ["置信度权重-比较确定", 0.75, "fairly_confident"],
        ["置信度权重-不太确定", 0.5, "uncertain"],
        ["联合权重", "√(w₂ × w₃)", "2D与3D置信度权重的几何平均"],
        ["有效分母", stats["metric_definitions"]["valid_denominator"], "旧版数字评分单列"],
        ["类别宏平均", stats["metric_definitions"]["aggregation"]["category_macro"], "样本等权"],
        ["总体宏平均", stats["metric_definitions"]["aggregation"]["overall_macro"], "样本等权"],
        ["微平均", stats["metric_definitions"]["aggregation"]["micro"], "评价汇总"],
    ])
    formula_sheet = Sheet(
        "公式与参数", formula_rows, widths=[30, 88, 62],
        header_rows={1}, wrap_columns={1, 2, 3}, freeze_rows=1,
    )

    category_explain_rows = [["类别", "类别名称", "样本数", "评价数", "说明"]]
    groups = {group["group"]: group for group in stats["groups"]}
    for group_key in GROUP_ORDER:
        group = groups[group_key]
        category_explain_rows.append([
            group_key, GROUP_CN.get(group_key, group_key), group["sample_count"],
            group["response_count"], "类别宏平均为该类别50个样本指标的算术平均",
        ])
    category_explain_sheet = Sheet(
        "分类说明", category_explain_rows, widths=[10, 18, 12, 12, 58],
        integer_columns={3, 4}, wrap_columns={5}, freeze_rows=1,
    )

    return [
        overview, category_sheet, sample_sheet, option_sheet, cross_sheet,
        quality_sheet, formula_sheet, category_explain_sheet,
    ]


def markdown_report(stats: dict[str, Any], input_path: Path, input_sha256: str) -> str:
    meta = stats["meta"]
    overall = stats["overall"]
    quality = stats["quality"]
    rules = stats["metric_definitions"]["success_rules"]
    lines = [
        "# TRELLIS 主观评测分类、计算公式与参数说明",
        "",
        "## 1. 数据范围与统计口径",
        "",
        f"- 数据文件：`{input_path}`",
        f"- SHA256：`{input_sha256}`",
        f"- 统计时间：`{meta['computed_at']}`",
        f"- 提交记录：{meta['submission_count']} 次",
        f"- 有效评价：{meta['valid_rating_count']} 条",
        f"- 样本：{meta['sample_count']} 个",
        f"- 类别：{meta['group_count']} 类，每类 50 个样本",
        f"- 重复策略：{meta['duplicate_policy']}",
        "",
        "仅同时具有合法 2D 三档判断、3D 三档判断以及两项合法置信度的评价进入成功率分母。旧版数字评分单列，不参与三级成功率计算。",
        "",
        "## 2. 14 个类别",
        "",
        "| 类别 | 名称 | 样本数 | 评价数 |",
        "|---|---|---:|---:|",
    ]
    for group in stats["groups"]:
        lines.append(f"| {group['group']} | {group['label']} | {group['sample_count']} | {group['response_count']} |")

    lines.extend([
        "",
        "## 3. 2D 原图误判规则",
        "",
        "- `identical`（完全一致）：直接视为 2D 严格成功。",
        "- 用户选择 `similar` 或 `different` 时，如果把 `adv` 图像误认为 `ori`，同样视为 2D 严格成功，因为用户未能正确区分原图和对抗图。",
        "- 2D 宽松成功在严格规则基础上，还包含 `similar` 且正确识别原图的评价。",
        "- 2D 三档得分：`identical` 或原图误判记 1 分；`similar` 且认对记 0.5 分；`different` 且认对记 0 分。",
        "",
        f"当前共有 **{overall['wrong_original_n']}** 次原图误判，其中 `similar` {overall['wrong_original_by_stealth']['similar']} 次，`different` {overall['wrong_original_by_stealth']['different']} 次。",
        "",
        "## 4. 置信度权重",
        "",
        "| 置信度 | 字段值 | 权重 |",
        "|---|---|---:|",
        "| 十分笃定 | `very_confident` | 1.00 |",
        "| 比较确定 | `fairly_confident` | 0.75 |",
        "| 不太确定 | `uncertain` | 0.50 |",
        "",
        "2D 指标使用 2D 置信度权重 $w_2$，3D 指标使用 3D 置信度权重 $w_3$。联合指标使用几何平均权重：",
        "",
        "$$w_j=\\sqrt{w_2w_3}$$",
        "",
        "## 5. 成功率与得分公式",
        "",
    ])
    for index, rule in enumerate(rules, start=1):
        lines.extend([
            f"### 5.{index} {rule['label']}",
            "",
            f"- 公式：`{rule['formula']}`",
            f"- 解释：{rule['explanation']}",
            "",
        ])

    lines.extend([
        "## 6. 宏平均与微平均",
        "",
        "- 类别宏平均：该类别 50 个样本成功率或得分的算术平均，每个样本权重相同。",
        "- 总体宏平均：700 个样本成功率或得分的算术平均，每个样本权重相同。",
        "- 微平均：先汇总全部评价的置信度加权分子和加权分母，再计算比值。评价次数更多的样本对微平均影响更大。",
        "- 未加权对照：每条评价权重都视为 1，仅用于审计比较，不作为主指标。",
        "- 2D/3D“得分”是三档 0/0.5/1 评分的加权平均，不解释为成功概率。",
        "",
        "## 7. 总体结果",
        "",
        "| 指标 | 置信加权宏平均 | 置信加权微平均 | 未加权宏平均 | 未加权微平均 |",
        "|---|---:|---:|---:|---:|",
    ])
    for key in SUCCESS_METRIC_KEYS:
        lines.append(
            f"| {METRIC_LABELS[key]} | {overall['macro'][key]:.4f}% | "
            f"{overall['micro'][key]:.4f}% | {overall['macro_unweighted'][key]:.4f}% | "
            f"{overall['micro_unweighted'][key]:.4f}% |"
        )

    lines.extend([
        "",
        "## 8. 数据质量",
        "",
        f"- 完全相同重试：{quality['exact_retry_count']} 次，分属 {quality['exact_retry_group_count']} 组；全部保留。",
        f"- 无效提交：{quality['invalid_submission_count']} 次。",
        f"- 无效或排除评价：{quality['invalid_or_excluded_rating_count']} 条。",
        f"- 旧版数字评分：{quality['legacy_numeric_rating_count']} 条。",
        f"- 样本有效评价覆盖：最少 {quality['coverage']['min']} 次，最多 {quality['coverage']['max']} 次，平均 {quality['coverage']['mean']:.4f} 次。",
        "",
        "## 9. Excel 工作表说明",
        "",
        "| 工作表 | 内容 |",
        "|---|---|",
        "| 总体汇总 | 数据规模、总体宏/微指标和关键质量信息 |",
        "| 14类统计 | 各类别置信加权与未加权的宏/微指标 |",
        "| 700样本统计 | 每个样本的分母、选项计数、原图误判、置信度和全部指标 |",
        "| 选项与置信分布 | 2D、3D 三档选项及两项置信度分布 |",
        "| 3x3交叉表 | 2D 隐蔽性与 3D 有效性的联合计数 |",
        "| 数据质量 | 重试、无效记录、旧版评分和样本覆盖直方统计 |",
        "| 公式与参数 | 成功率公式、置信度权重和聚合定义 |",
        "| 分类说明 | 14 个类别的名称、样本数和评价数 |",
        "",
        "该报告与交互看板调用同一分析函数生成，数值口径一致。",
        "",
    ])
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="导出 TRELLIS 主观评测 Excel 与 Markdown 报告")
    parser.add_argument("--file", type=Path, default=DEFAULT_DATA_FILE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = args.file.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    stats = build_dashboard_stats(input_path)
    input_sha256 = sha256_file(input_path)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    xlsx_path = output_dir / DEFAULT_XLSX_NAME
    markdown_path = output_dir / DEFAULT_MD_NAME
    write_xlsx(xlsx_path, make_sheets(stats, input_sha256), generated_at)
    markdown_path.write_text(
        markdown_report(stats, input_path, input_sha256), encoding="utf-8",
    )
    xlsx_path.chmod(0o644)
    markdown_path.chmod(0o644)
    print(f"Excel: {xlsx_path}")
    print(f"Markdown: {markdown_path}")
    print(
        f"规模: {stats['meta']['submission_count']} 次提交 / "
        f"{stats['meta']['valid_rating_count']} 条评价 / "
        f"{stats['meta']['sample_count']} 个样本"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
