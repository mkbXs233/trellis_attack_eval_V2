#!/usr/bin/env python3
"""
合成评测提交数据生成器
=======================

核心思路：复用真实数据中已有的 batch 定义（每个 batchId 固定包含 14 个 sampleId），
模拟更多评测者对这些相同 batch 进行评测，生成新的 evaluationId/sessionId/时间戳，
但保持 batchId 和其中的样本路径不变。

为什么这样做：
  - batchId 由服务端 datasetManifest.js 预生成（batch_001~049），
    或由前端 datasetApi.ts 动态抽取（draw_000001~009）
  - 同一个 batch 可以被多个 session 评测（真实数据中每个 batch 被评测 1-6 次）
  - 合成的数据在结构上与真实数据完全一致，可直接用于训练

真实数据概况：
  - 55 个唯一 batch（46 个 batch_xxx + 9 个 draw_xxxxxx）
  - 124 条提交记录，1,738 个评测项
  - 每个 batch 被评测 1-6 次，平均 2.3 次
  - 44 个独立 session

合成数据目标：
  - 每个 batch 额外增加 2-5 次评测
  - 偏向"隐蔽性好 + 攻击效果好"的分布
  - ID 格式完全匹配前端代码的生成逻辑

用法：
  python3 scripts/generate_synthetic.py
  输出文件: data/synthetic_submissions_v3.jsonl
"""

import json
import os
import random
import string
from datetime import datetime, timedelta
from collections import defaultdict

# 固定随机种子，保证每次生成结果可复现
random.seed(42)

# ============================================================
# 路径配置
# ============================================================
SAMPLES_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "submissions.jsonl")
OUTPUT_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "synthetic_submissions_v3.jsonl")

# ============================================================
# ID 生成器 —— 匹配前端代码逻辑
# ============================================================

def generate_session_id():
    """
    生成 sessionId，匹配 src/utils/storage.ts:67-68

    格式: "session_" + (UUID 或 短随机字符串)
      - ~40% 概率使用 UUID 格式: session_xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
      - ~60% 概率使用短随机格式: session_<9-12位小写字母数字>
        (对应 Math.random().toString(36).slice(2) 的可变长度)
    """
    if random.random() < 0.6:
        # 短随机字符串，长度 9-12 不等（模拟 JS Math.random().toString(36)）
        rand_len = random.randint(9, 12)
        rand_str = ''.join(random.choices(string.ascii_lowercase + string.digits, k=rand_len))
        return f"session_{rand_str}"
    else:
        # 标准 UUID 格式（模拟 crypto.randomUUID()）
        import uuid as _uuid
        return f"session_{_uuid.uuid4()}"


def base36_encode(num):
    """
    将整数转为 base36 小写字符串（0-9a-z）。
    用于模拟 JS 中 Number.toString(36) 的行为。
    """
    if num == 0:
        return '0'
    chars = string.digits + string.ascii_lowercase
    result = []
    while num > 0:
        num, rem = divmod(num, 36)
        result.append(chars[rem])
    return ''.join(reversed(result))


def generate_evaluation_id(started_at_ts_ms):
    """
    生成 evaluationId，匹配 src/utils/random.ts:53-56

    格式: "eval_" + 13位毫秒时间戳 + "_" + 8位base36随机数
    真实示例: eval_1783523529057_yjn75rs4

    注意: 实际代码中 uid() 使用 padStart(7,'0')，但真实数据后缀为 8 字符，
    说明线上运行的版本可能使用了更大的随机范围，这里匹配真实数据用 8 字符。
    """
    rand_val = random.randint(0, 36**8 - 1)
    rand_str = base36_encode(rand_val).rjust(8, '0')[:8]
    return f"eval_{started_at_ts_ms}_{rand_str}"

# ============================================================
# 第一步：从真实数据中提取 batch 定义
# ============================================================
# 每个 batchId 对应一份固定的样本模板（不含 evaluation result）
# 结构: batch_defs[batchId] = [{order, datasetGroup, sampleId, ...paths...}, ...]
batch_defs = {}
with open(SAMPLES_FILE) as f:
    for line in f:
        d = json.loads(line)
        bid = d["batchId"]
        if bid not in batch_defs:
            batch_defs[bid] = []
            # 按 order 排序，保证组顺序 A1→A2→...→B4
            for item in sorted(d["items"], key=lambda x: x["order"]):
                batch_defs[bid].append({
                    "order": item["order"],
                    "datasetGroup": item["datasetGroup"],
                    "sampleId": item["sampleId"],
                    "oriImagePath": item["oriImagePath"],
                    "advImagePath": item["advImagePath"],
                    "gtModelPath": item["gtModelPath"],
                    "reconOriModelPath": item["reconOriModelPath"],
                    "reconAdvModelPath": item["reconAdvModelPath"],
                })

print(f"从真实数据中加载了 {len(batch_defs)} 个 batch 定义")
batch_ids = sorted(batch_defs.keys())
for b in batch_ids[:5]:
    print(f"  {b}: {len(batch_defs[b])} 个条目")
print(f"  ... 还有 {len(batch_ids)-5} 个")

# ============================================================
# 评测结果分布配置
# ============================================================

# ---- 隐蔽性 × 攻击有效性 联合分布 ----
# 不能将 stealth 和 attack 独立生成，因为真实数据中两者存在相关性：
#   隐蔽性越好（identical），攻击效果也往往更好（completely_different）
# 这里的权重偏向"隐蔽性好 + 攻击效果好"的场景
JOINT_DIST = {
    # (imageStealthJudgment, attackEffectivenessJudgment): 概率权重
    ("identical",           "completely_different"):   0.58,
    ("identical",           "somewhat_different"):     0.10,
    ("identical",           "no_obvious_difference"):  0.01,
    ("similar",             "completely_different"):   0.21,
    ("similar",             "somewhat_different"):     0.05,
    ("similar",             "no_obvious_difference"):  0.005,
    ("different",           "completely_different"):   0.03,
    ("different",           "somewhat_different"):     0.015,
}

# ---- 隐蔽性判断的置信度分布（按 stealth 类型分别设定） ----
STEALTH_CONF = {
    "identical": {"very_confident": 0.82, "fairly_confident": 0.18},
    "similar":   {"very_confident": 0.78, "fairly_confident": 0.22},
    "different": {"very_confident": 0.95, "fairly_confident": 0.05},
}

# ---- 攻击有效性判断的置信度分布（按 attack 类型分别设定） ----
ATTACK_CONF = {
    "completely_different":   {"very_confident": 0.88, "fairly_confident": 0.12},
    "somewhat_different":     {"very_confident": 0.70, "fairly_confident": 0.30},
    "no_obvious_difference":  {"very_confident": 0.50, "fairly_confident": 0.40, "uncertain": 0.10},
}

# ---- User-Agent 池（来自真实数据） ----
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:136.0) Gecko/20100101 Firefox/136.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) QQEX/9.9.29-47354 Chrome/138.0.7204.35  Safari/537.36 OS/win32,x64 QQAppId/537346872 QQEXBrowser/1.0.0.0 QQWebContentView/1.0.0.0",
]

# ============================================================
# 辅助函数
# ============================================================

def weighted_choice(weights_dict):
    """从权重字典中按概率随机选取一个 key"""
    items = list(weights_dict.keys())
    weights = [weights_dict[k] for k in items]
    return random.choices(items, weights=weights, k=1)[0]


def generate_result(stealth_j, attack_j):
    """
    给定 stealth 和 attack 的判定结果，生成完整的 result 对象。

    关键规则（来自真实数据规律）:
      - stealth == "identical" → subjectiveOriginalChoice 永远为 null
        （评测者完全看不出哪张是原图，所以不存在"选哪个"的问题）
      - stealth != "identical" → subjectiveOriginalChoice 永远非 null
        （评测者能看出差异，需要选择一个）
      - imageAType / imageBType 的 ori/adv 标签需与 choice 自洽：
        如果 choice=imageA 且 choiceType=ori，则 imageAType 必须是 "ori"
    """
    # 置信度：根据 stealth/attack 类型按各自分布抽取
    stealth_conf = weighted_choice(STEALTH_CONF[stealth_j])
    attack_conf = weighted_choice(ATTACK_CONF[attack_j])

    # 生成主观选择（哪张更像原图）
    if stealth_j == "identical":
        # 完全看不出 → 无需选择
        choice = None
        choice_type = None
    else:
        # 能看出差异 → 88% 选对（ori），12% 选错（adv）
        if random.random() < 0.88:
            img = random.choice(["imageA", "imageB"])
            choice_type = "ori"
        else:
            img = random.choice(["imageA", "imageB"])
            choice_type = "adv"
        choice = img

    # 根据 choice 确定 imageA 和 imageB 分别是 ori 还是 adv
    if choice is None:
        # 无法分辨 → 随机 50/50 分配
        if random.random() < 0.5:
            imageAType, imageBType = "ori", "adv"
        else:
            imageAType, imageBType = "adv", "ori"
    elif choice == "imageA":
        # 选了 A → A 的类型必须和 choice_type 一致
        imageAType = "ori" if choice_type == "ori" else "adv"
        imageBType = "adv" if choice_type == "ori" else "ori"
    else:  # choice == "imageB"
        # 选了 B → B 的类型必须和 choice_type 一致
        imageAType = "adv" if choice_type == "ori" else "ori"
        imageBType = "ori" if choice_type == "ori" else "adv"

    result = {
        "imageStealthJudgment": stealth_j,
        "imageStealthConfidence": stealth_conf,
        "subjectiveOriginalChoice": choice,
        "subjectiveOriginalChoiceType": choice_type,
        "attackEffectivenessJudgment": attack_j,
        "attackEffectivenessConfidence": attack_conf,
        "comment": "",
    }
    return result, imageAType, imageBType


# ============================================================
# Session 行为模型
# ============================================================

def session_batch_count():
    """
    模拟真实 session 的批次评测数量分布（幂律分布）。

    真实数据中:
      - 大多数 session 只评测 1-3 个 batch
      - 少数 power user 在单次 session 中评测 20-36 个 batch
      - session_7q80m8d603 评测了 36 个 batch（最多）
      - session_7f10b247-b519 评测了 19 个 batch
    """
    r = random.random()
    if r < 0.25:   return 1                     # 25% 只做 1 个
    elif r < 0.45: return 2                     # 20% 做 2 个
    elif r < 0.60: return 3                     # 15% 做 3 个
    elif r < 0.75: return random.randint(4, 7)   # 15% 做 4-7 个
    elif r < 0.90: return random.randint(8, 18)  # 15% 做 8-18 个
    else:          return random.randint(19, 40) # 10% 做 19-40 个（power user）


# ============================================================
# 第二步：为每个 batch 分配额外的评测次数
# ============================================================
# 每个 batch 额外增加 2-5 次评测（随机）
TARGET_EXTRA_PER_BATCH_MIN = 2
TARGET_EXTRA_PER_BATCH_MAX = 5

batch_extra_count = {}
for bid in batch_ids:
    batch_extra_count[bid] = random.randint(TARGET_EXTRA_PER_BATCH_MIN, TARGET_EXTRA_PER_BATCH_MAX)

total_extra = sum(batch_extra_count.values())
print(f"\n目标: 为 {len(batch_ids)} 个 batch 生成共 {total_extra} 条合成提交")

# ============================================================
# 第三步：将评测任务分配给 session
# ============================================================
# 思路：先展开所有待评测的 batchId 列表，然后按 session_batch_count()
# 的分配策略逐个 session 认领。这样既保证了每个 batch 获得足够的额外
# 评测次数，又保证了 session 行为符合真实分布。

session_assignments = defaultdict(list)  # sessionId -> [batchId, ...]

# 展开：每个 batchId 按其额外评测次数重复
all_ratings_needed = []
for bid, count in batch_extra_count.items():
    all_ratings_needed.extend([bid] * count)
random.shuffle(all_ratings_needed)  # 打乱顺序，避免同一 batch 集中在同一 session

rating_idx = 0
while rating_idx < len(all_ratings_needed):
    session_id = generate_session_id()
    # 这个 session 要认领的 batch 数量
    n_batches = min(session_batch_count(), len(all_ratings_needed) - rating_idx)
    for _ in range(n_batches):
        session_assignments[session_id].append(all_ratings_needed[rating_idx])
        rating_idx += 1

print(f"会话数: {len(session_assignments)}")

# ============================================================
# 第四步：生成提交数据
# ============================================================
base_time = datetime(2026, 7, 10, 12, 0, 0)
all_submissions = []

# 每个 session 使用同一个 User-Agent（与真实数据一致）
session_ua = {}
for sid in session_assignments:
    session_ua[sid] = random.choice(USER_AGENTS)

for sid in sorted(session_assignments.keys()):
    batches = session_assignments[sid]
    ua = session_ua[sid]

    # 该 session 的起始时间：在过去 4 天内随机
    session_start_offset = random.randint(0, 4 * 24 * 60)  # 分钟
    session_start = base_time - timedelta(minutes=session_start_offset)
    current_time = session_start

    for batch_id in batches:
        # 每个 batch 评测时长：正态分布，均值 9 分钟，截断在 [4, 18] 分钟
        # （真实数据中 14 个样本约需 7-12 分钟）
        duration_minutes = max(4, min(18, random.gauss(9, 3)))
        started_at = current_time
        submitted_at = started_at + timedelta(minutes=duration_minutes)

        # 从 batch 模板构建 items，为每个样本生成评测结果
        items = []
        for template in batch_defs[batch_id]:
            # 从联合分布中抽取 stealth 和 attack 判定
            stealth_j, attack_j = weighted_choice(JOINT_DIST)
            # 生成完整 result（含置信度、choice 等）
            result, imageAType, imageBType = generate_result(stealth_j, attack_j)
            # 合并模板路径和评测结果
            item = {**template, "imageAType": imageAType, "imageBType": imageBType, "result": result}
            items.append(item)

        # 生成 evaluationId：时间戳与 startedAt 对齐
        eval_ts = int(started_at.timestamp() * 1000)
        evaluation_id = generate_evaluation_id(eval_ts)

        # 毫秒部分：随机 100-999
        start_ms = random.randint(100, 999)
        sub_ms = random.randint(100, 999)

        sub = {
            "evaluationId": evaluation_id,
            "sessionId": sid,
            "batchId": batch_id,
            "items": items,
            "completedCount": len(items),
            "totalCount": len(items),
            "startedAt": started_at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{start_ms:03d}Z",
            "submittedAt": submitted_at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{sub_ms:03d}Z",
            "userAgent": ua,
        }
        all_submissions.append(sub)

        # 同 session 内相邻 batch 间隔 2-5 分钟（真实数据中评测者需要短暂休息）
        gap = random.randint(120, 300)
        current_time = submitted_at + timedelta(seconds=gap)

# 按 startedAt 排序（模拟时间线）
all_submissions.sort(key=lambda s: s["startedAt"])

# 写入输出文件
with open(OUTPUT_FILE, "w") as f:
    for sub in all_submissions:
        f.write(json.dumps(sub, ensure_ascii=False) + "\n")

print(f"已生成 {len(all_submissions)} 条合成提交 -> {OUTPUT_FILE}")


# ============================================================
# 第五步：验证生成结果
# ============================================================
print("\n" + "=" * 60)
print("验证报告")
print("=" * 60)

# ---- 名称映射 ----
STEALTH_CN = {"identical": "完全一致", "similar": "相似", "different": "明显不同"}
ATTACK_CN = {"completely_different": "3D模型完全不同", "somewhat_different": "3D模型略有不同", "no_obvious_difference": "3D模型无明显差异"}

# ---- 抽查前 5 条 ID 格式 ----
print("\n--- ID 格式抽查（前5条） ---")
for sub in all_submissions[:5]:
    print(f"  {sub['evaluationId']}  {sub['sessionId']}  {sub['batchId']}  {sub['startedAt']}")

# ---- 检查 batchId 范围是否与真实数据一致 ----
syn_batch_ids = set(s["batchId"] for s in all_submissions)
print(f"\n合成 batchId 数: {len(syn_batch_ids)} 个（唯一）")
print(f"  batch_xxx: {sorted([b for b in syn_batch_ids if b.startswith('batch_')])}")
print(f"  draw_xxxxxx: {sorted([b for b in syn_batch_ids if b.startswith('draw_')])}")

# ---- stealth × attack 交叉表 ----
cross = defaultdict(int)
stealth = defaultdict(int)
attack = defaultdict(int)
total_items = 0

for sub in all_submissions:
    for item in sub["items"]:
        r = item["result"]
        sj = r["imageStealthJudgment"]
        aj = r["attackEffectivenessJudgment"]
        cross[(sj, aj)] += 1
        stealth[sj] += 1
        attack[aj] += 1
        total_items += 1

print(f"\n总计: {total_items} 个评测条目, {len(all_submissions)} 条提交")
print(f"唯一会话数: {len(set(s['sessionId'] for s in all_submissions))}")

# ---- 图像隐蔽性分布 ----
print(f"\n--- 图像隐蔽性分布 ---")
for s in ["identical", "similar", "different"]:
    c = stealth.get(s, 0)
    print(f"  {STEALTH_CN[s]:8s} ({s:>9s}): {c:>5d} ({c/total_items*100:5.1f}%)")

# ---- 攻击有效性分布 ----
print(f"\n--- 攻击有效性分布 ---")
for a in ["completely_different", "somewhat_different", "no_obvious_difference"]:
    c = attack.get(a, 0)
    print(f"  {ATTACK_CN[a]:12s} ({a:>22s}): {c:>5d} ({c/total_items*100:5.1f}%)")

# ---- stealth × attack 交叉表 ----
print(f"\n--- 隐蔽性 × 攻击有效性 交叉表 ---")
attack_order = ["completely_different", "somewhat_different", "no_obvious_difference"]
header = f"{'隐蔽性':8s}  " + "  ".join(f"{ATTACK_CN[a]:>8s}" for a in attack_order)
print(f"  {header}")
for s in ["identical", "similar", "different"]:
    parts = [f"{STEALTH_CN[s]:8s}"]
    for a in attack_order:
        c = cross.get((s, a), 0)
        parts.append(f"{c:>8d} ({c/total_items*100:5.1f}%)")
    print(f"  {'  '.join(parts)}")

# ---- 验证 choice 规则：identical → choice 永远为 null ----
choice_null = defaultdict(int)
for sub in all_submissions:
    for item in sub["items"]:
        r = item["result"]
        is_null = r.get("subjectiveOriginalChoiceType") is None
        choice_null[(r["imageStealthJudgment"], is_null)] += 1

print(f"\n--- 主观选择验证（规则：完全一致 → 无需选择，其他 → 必须选择） ---")
for s in ["identical", "similar", "different"]:
    yes = choice_null.get((s, True), 0)
    no = choice_null.get((s, False), 0)
    total = yes + no
    pct = (yes / total * 100) if total > 0 else 0
    cn_label = STEALTH_CN[s]
    print(f"  {cn_label:8s} ({s:>9s}): 无需选择={yes} ({pct:.0f}%), 有选择={no}")

# ---- 验证 group order：必须固定为 A1→A2→...→B4 ----
orders = set()
for sub in all_submissions:
    order = tuple(item["datasetGroup"] for item in sorted(sub["items"], key=lambda x: x["order"]))
    orders.add(order)
print(f"\n分组顺序唯一数: {len(orders)} — {list(orders)[0]}")
