#!/usr/bin/env python3
"""导出不使用置信度加权的 TRELLIS 主观评测 Excel 与 Markdown 报告。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .analyze_submissions import GROUP_ORDER
    from .dashboard_server import DEFAULT_DATA_FILE, GROUP_CN, build_dashboard_stats
    from .export_dashboard_report import Sheet, sha256_file, write_xlsx
except ImportError:
    from analyze_submissions import GROUP_ORDER
    from dashboard_server import DEFAULT_DATA_FILE, GROUP_CN, build_dashboard_stats
    from export_dashboard_report import Sheet, sha256_file, write_xlsx


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "analysis" / "subjective_evaluation_unweighted"
XLSX_NAME = "TRELLIS主观评测详细分析_不含置信度加权.xlsx"
MARKDOWN_NAME = "TRELLIS主观评测分类公式与参数说明_不含置信度加权.md"

PRIMARY_METRICS = (
    "stealth_strict",
    "stealth_lenient",
    "stealth_weighted_score",
    "attack_strict",
    "attack_lenient",
    "attack_weighted_score",
)

METRIC_LABELS = {
    "stealth_strict": "2D严格成功率",
    "stealth_lenient": "2D宽松成功率",
    "stealth_weighted_score": "2D三档得分",
    "attack_strict": "3D严格成功率",
    "attack_lenient": "3D宽松成功率",
    "attack_weighted_score": "3D三档得分",
}

FORMULAS = [
    (
        "2D严格成功率",
        "(identical数量 + similar/different中原图误判数量) / nᵢ × 100%",
        "完全一致，或用户把adv误认为ori，均视为隐蔽性攻击成功。",
    ),
    (
        "2D宽松成功率",
        "(identical数量 + similar数量 + different中原图误判数量) / nᵢ × 100%",
        "大体相近全部计入；区别显著仅在原图判断错误时计入。",
    ),
    (
        "2D三档得分",
        "Σs₂ / nᵢ × 100；s₂=1(identical或原图误判), 0.5(similar且认对), 0(different且认对)",
        "0.5是选项等级分值，不是置信度权重；该指标是得分，不是成功概率。",
    ),
    (
        "3D严格成功率",
        "completely_different数量 / nᵢ × 100%",
        "只有3D mesh完全不同计为严格成功。",
    ),
    (
        "3D宽松成功率",
        "(completely_different数量 + somewhat_different数量) / nᵢ × 100%",
        "3D mesh完全不同或比较不同均计为宽松成功。",
    ),
    (
        "3D三档得分",
        "(completely_different + 0.5×somewhat_different) / nᵢ × 100",
        "0.5是选项等级分值，不是置信度权重；该指标是得分，不是成功概率。",
    ),
]


def make_sheets(stats: dict[str, Any], input_sha256: str) -> list[Sheet]:
    meta = stats["meta"]
    overall = stats["overall"]
    quality = stats["quality"]

    overview_rows: list[list[Any]] = [
        ["TRELLIS 主观评测详细分析（不含置信度加权）", None, None],
        ["数据文件", meta["data_file"]],
        ["SHA256", input_sha256],
        ["统计时间", meta["computed_at"]],
        ["提交数", meta["submission_count"], "完全相同重试保留"],
        ["有效评价数", meta["valid_rating_count"], "每条评价权重恒为1"],
        ["样本数", meta["sample_count"], "14类×50样本"],
        [],
        ["指标", "700样本等权宏平均", "逐评价微平均"],
    ]
    for key in PRIMARY_METRICS:
        overview_rows.append([
            METRIC_LABELS[key], f'{overall["macro_unweighted"][key]:.4f}%',
            f'{overall["micro_unweighted"][key]:.4f}%',
        ])
    overview_rows.extend([
        [],
        ["关键数据质量项", "数值", "说明"],
        ["原图ori/adv误判", overall["wrong_original_n"], f'大体相近 {overall["wrong_original_by_stealth"]["similar"]}；区别显著 {overall["wrong_original_by_stealth"]["different"]}'],
        ["完全相同重试", quality["exact_retry_count"], f'{quality["exact_retry_group_count"]}组，保留在统计中'],
        ["无效提交", quality["invalid_submission_count"], "不进入分母"],
        ["置信度处理", "不参与计算", "不作为权重，不改变分子或分母"],
    ])
    overview = Sheet(
        "总体汇总", overview_rows, widths=[34, 25, 52], title_rows={1},
        header_rows={9, 17}, integer_columns={2},
        wrap_columns={1, 2, 3}, freeze_rows=0, auto_filter=False,
    )

    category_header = ["类别", "类别名称", "样本数", "评价数", "有效分母", "原图误判数"]
    category_header.extend(f"宏平均-{METRIC_LABELS[key]}" for key in PRIMARY_METRICS)
    category_header.extend(f"微平均-{METRIC_LABELS[key]}" for key in PRIMARY_METRICS)
    category_rows = [category_header]
    for group in stats["groups"]:
        category_rows.append([
            group["group"], group["label"], group["sample_count"],
            group["response_count"], group["valid_n"], group["wrong_original_n"],
            *(group["macro_unweighted"][key] for key in PRIMARY_METRICS),
            *(group["micro_unweighted"][key] for key in PRIMARY_METRICS),
        ])
    category_sheet = Sheet(
        "14类统计", category_rows,
        widths=[10, 16, 11, 12, 12, 13] + [20] * (2 * len(PRIMARY_METRICS)),
        integer_columns={3, 4, 5, 6},
        percent_columns=set(range(7, 7 + 2 * len(PRIMARY_METRICS))),
        freeze_rows=1,
    )

    sample_header = [
        "类别", "类别名称", "sampleId", "全部评价数", "有效分母", "排除数",
        "2D-完全一致", "2D-大体相近", "2D-区别显著",
        "需判断原图数", "原图误判数",
        "3D-完全不同", "3D-比较不同", "3D-无明显差异",
    ]
    sample_header.extend(METRIC_LABELS[key] for key in PRIMARY_METRICS)
    sample_rows = [sample_header]
    for sample in stats["samples"]:
        sample_rows.append([
            sample["group"], sample["group_label"], sample["sample_id"],
            sample["response_count"], sample["valid_n"], sample["excluded_n"],
            sample["stealth_counts"]["identical"], sample["stealth_counts"]["similar"],
            sample["stealth_counts"]["different"], sample["original_choice_eligible_n"],
            sample["wrong_original_n"],
            sample["attack_counts"]["completely_different"],
            sample["attack_counts"]["somewhat_different"],
            sample["attack_counts"]["no_obvious_difference"],
            *(sample["unweighted_metrics"][key] for key in PRIMARY_METRICS),
        ])
    sample_sheet = Sheet(
        "700样本统计", sample_rows,
        widths=[9, 15, 38] + [13] * 11 + [20] * len(PRIMARY_METRICS),
        integer_columns=set(range(4, 15)),
        percent_columns=set(range(15, 15 + len(PRIMARY_METRICS))),
        freeze_rows=1,
    )

    option_rows = [["维度", "选项代码", "中文标签", "数量", "占比"]]
    for dimension, field_name in (
        ("2D图像攻击隐蔽性", "stealth_distribution"),
        ("3D mesh攻击有效性", "attack_distribution"),
    ):
        for row in overall[field_name]:
            option_rows.append([dimension, row["key"], row["label"], row["count"], row["percent"]])
    option_sheet = Sheet(
        "主观选项分布", option_rows, widths=[24, 30, 30, 14, 16],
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
        "2D与3D交叉表", cross_rows, widths=[28, 24, 24, 24, 14],
        integer_columns={2, 3, 4, 5}, freeze_rows=1,
    )

    quality_rows = [
        ["数据质量项", "数值", "解释"],
        ["提交记录数", meta["submission_count"], "JSONL有效行数"],
        ["有效评价数", meta["valid_rating_count"], "本次逐评价等权"],
        ["完全相同重试数", quality["exact_retry_count"], "保留在统计中，只作提示"],
        ["完全相同重试组数", quality["exact_retry_group_count"], "按内容指纹分组"],
        ["无效提交数", quality["invalid_submission_count"], "不进入分母"],
        ["无效或排除评价数", quality["invalid_or_excluded_rating_count"], "不进入分母"],
        ["旧版数字评分数", quality["legacy_numeric_rating_count"], "单列，不进入三档指标"],
        ["样本覆盖最小值", quality["coverage"]["min"], "单样本有效评价数"],
        ["样本覆盖最大值", quality["coverage"]["max"], "单样本有效评价数"],
        ["样本覆盖平均值", quality["coverage"]["mean"], "700样本算术平均"],
        [],
        ["覆盖次数", "样本数", "解释"],
    ]
    for coverage, count in quality["coverage"]["histogram"].items():
        quality_rows.append([int(coverage), count, f"{count}个样本获得{coverage}次有效评价"])
    quality_sheet = Sheet(
        "数据质量", quality_rows, widths=[25, 18, 52], header_rows={1, 13},
        integer_columns={1, 2}, wrap_columns={3}, freeze_rows=1, auto_filter=False,
    )

    formula_rows = [["指标/参数", "公式或取值", "解释"]]
    formula_rows.extend([list(row) for row in FORMULAS])
    formula_rows.extend([
        [],
        ["评价权重", "所有有效评价均为1", "完全不使用置信度权重"],
        ["置信度字段", "忽略", "不进入分子、分母或分组权重"],
        ["类别宏平均", "类别内50个样本指标的算术平均", "每个样本等权"],
        ["总体宏平均", "700个样本指标的算术平均", "每个样本等权"],
        ["微平均", "汇总全部评价后计算", "评价次数多的样本影响更大"],
        ["重复重试", "保留", "8次完全相同重试不排除"],
    ])
    formula_sheet = Sheet(
        "公式与参数", formula_rows, widths=[32, 92, 64],
        header_rows={1}, wrap_columns={1, 2, 3}, freeze_rows=1,
    )

    groups = {group["group"]: group for group in stats["groups"]}
    classification_rows = [["类别", "类别名称", "样本数", "评价数", "宏平均定义"]]
    for group_key in GROUP_ORDER:
        group = groups[group_key]
        classification_rows.append([
            group_key, GROUP_CN.get(group_key, group_key), group["sample_count"],
            group["response_count"], "该类别50个样本指标的算术平均",
        ])
    classification_sheet = Sheet(
        "分类说明", classification_rows, widths=[10, 18, 12, 12, 54],
        integer_columns={3, 4}, wrap_columns={5}, freeze_rows=1,
    )

    return [
        overview, category_sheet, sample_sheet, option_sheet, cross_sheet,
        quality_sheet, formula_sheet, classification_sheet,
    ]


def markdown_report(stats: dict[str, Any], input_path: Path, input_sha256: str) -> str:
    meta = stats["meta"]
    overall = stats["overall"]
    quality = stats["quality"]
    lines = [
        "# TRELLIS 主观评测分类、公式与参数说明（不含置信度加权）",
        "",
        "## 1. 数据范围",
        "",
        f"- 数据文件：`{input_path}`",
        f"- SHA256：`{input_sha256}`",
        f"- 统计时间：`{meta['computed_at']}`",
        f"- 提交记录：{meta['submission_count']} 次",
        f"- 有效评价：{meta['valid_rating_count']} 条",
        f"- 样本：{meta['sample_count']} 个",
        f"- 分类：{meta['group_count']} 类，每类 50 个样本",
        "- 本报告中每条有效评价的权重恒为 1，置信度字段完全不参与分子、分母或聚合权重。",
        f"- 重复策略：{meta['duplicate_policy']}",
        "",
        "## 2. 主观选项分类",
        "",
        "### 2.1 2D 图像攻击隐蔽性",
        "",
        "| 选项 | 代码 | 数量 | 占比 |",
        "|---|---|---:|---:|",
    ]
    for row in overall["stealth_distribution"]:
        lines.append(f"| {row['label']} | `{row['key']}` | {row['count']} | {row['percent']:.4f}% |")
    lines.extend([
        "",
        "### 2.2 3D mesh 攻击有效性",
        "",
        "| 选项 | 代码 | 数量 | 占比 |",
        "|---|---|---:|---:|",
    ])
    for row in overall["attack_distribution"]:
        lines.append(f"| {row['label']} | `{row['key']}` | {row['count']} | {row['percent']:.4f}% |")

    lines.extend([
        "",
        "## 3. 2D 原图误判处理",
        "",
        "当用户选择“大体相近”或“区别显著”，但把对抗图 `adv` 误认为原图 `ori` 时，仍认为 2D 隐蔽性攻击成功。原因是用户虽然看出了差异，却无法正确判断哪张图是真实原图。",
        "",
        f"当前数据共有 **{overall['wrong_original_n']}** 次原图误判：",
        "",
        f"- 大体相近但原图误判：{overall['wrong_original_by_stealth']['similar']} 次",
        f"- 区别显著但原图误判：{overall['wrong_original_by_stealth']['different']} 次",
        "",
        "## 4. 样本级公式",
        "",
        "设样本 $i$ 有 $n_i$ 次有效评价。每次评价权重均为 1。",
        "",
    ])
    for index, (label, formula, explanation) in enumerate(FORMULAS, start=1):
        lines.extend([
            f"### 4.{index} {label}",
            "",
            f"- 公式：`{formula}`",
            f"- 解释：{explanation}",
            "",
        ])

    lines.extend([
        "## 5. 14 类与总体聚合",
        "",
        "- 类别宏平均：该类别 50 个样本指标的算术平均，每个样本权重相同。",
        "- 总体宏平均：700 个样本指标的算术平均，每个样本权重相同。",
        "- 微平均：汇总一个类别或全部数据中的逐评价成功数、等级得分和评价数后计算。",
        "- 由于每个样本评价次数为 4–13 次，宏平均与微平均可能略有差异。",
        "",
        "## 6. 14 个类别",
        "",
        "| 类别 | 名称 | 样本数 | 评价数 |",
        "|---|---|---:|---:|",
    ])
    for group in stats["groups"]:
        lines.append(f"| {group['group']} | {group['label']} | {group['sample_count']} | {group['response_count']} |")

    lines.extend([
        "",
        "## 7. 总体结果（不含置信度加权）",
        "",
        "| 指标 | 700样本等权宏平均 | 逐评价微平均 |",
        "|---|---:|---:|",
    ])
    for key in PRIMARY_METRICS:
        lines.append(
            f"| {METRIC_LABELS[key]} | {overall['macro_unweighted'][key]:.4f}% | "
            f"{overall['micro_unweighted'][key]:.4f}% |"
        )

    lines.extend([
        "",
        "## 8. 数据质量",
        "",
        f"- 完全相同重试：{quality['exact_retry_count']} 次，共 {quality['exact_retry_group_count']} 组；全部保留。",
        f"- 无效提交：{quality['invalid_submission_count']} 次。",
        f"- 无效或排除评价：{quality['invalid_or_excluded_rating_count']} 条。",
        f"- 样本有效评价覆盖：最少 {quality['coverage']['min']} 次，最多 {quality['coverage']['max']} 次，平均 {quality['coverage']['mean']:.4f} 次。",
        "",
        "## 9. Excel 工作表说明",
        "",
        "| 工作表 | 内容 |",
        "|---|---|",
        "| 总体汇总 | 数据规模、无置信加权宏/微指标和关键质量信息 |",
        "| 14类统计 | 各类别 2D、3D 的宏平均和微平均 |",
        "| 700样本统计 | 每个样本的分母、选项计数、原图误判和六项指标 |",
        "| 主观选项分布 | 2D、3D 三档选项的总体数量和占比 |",
        "| 2D与3D交叉表 | 两项主观判断的 3×3 联合计数 |",
        "| 数据质量 | 重试、无效记录和样本覆盖分布 |",
        "| 公式与参数 | 六项指标公式及宏/微平均定义 |",
        "| 分类说明 | 14 个类别名称、样本数和评价数 |",
        "",
        "置信度字段虽然存在于原始记录中，但本报告未读取其数值作为权重。",
        "",
    ])
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="导出不含置信度加权的 TRELLIS 分析报告")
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
    xlsx_path = output_dir / XLSX_NAME
    markdown_path = output_dir / MARKDOWN_NAME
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
    print(f"置信度加权: 否")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
