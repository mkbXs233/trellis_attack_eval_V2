# Trellis Attack Eval 最新完整修改要求汇总

更新时间：2026-07-08

本文总结本轮对话中对 `trellis-attack-eval_v2` 评测平台提出的全部需求，并提炼为当前应遵循的最新、完整实现规格。若早期需求与后续需求冲突，以本文的“最终要求”为准。

## 1. 项目范围

- 修改对象为当前项目：`/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2`。
- 当前评测平台应使用真实数据集，不再使用前端 mock 或占位数据。
- 前端构建产物 `dist/` 需要随源码修改同步更新，因为服务端静态托管使用 `dist/`。
- 数据文件不得复制进前端 `src/`，必须通过服务端静态资源路由和 manifest 加载。

## 2. 首页最终要求

- 首页不显示“评测规则”卡片或规则区域。
- 首页保留：
  - 平台标题和用途说明；
  - 两个评测维度说明；
  - 在线容量提示；
  - 开始评测按钮。
- 开始按钮文案应体现当前批次策略：从 14 类中分层随机抽取样本开始评测。

## 3. 最新真实数据集要求

当前项目 `data/` 文件夹已更新为新版完整真实数据集，类别为 14 类：

```text
A1, A2, A3, A4, A5, A6, A7, A8, A9, A10
B1, B2, B3, B4
```

后端只应识别上述 14 类目录，忽略其他目录，例如 `_sheets`、`blend_experiment` 等。

每一类目录应包含以下固定子目录：

```text
images/        # ori 原图
adv_images/    # adv 对抗图
meshes/        # Ground truth / 原始参考 3D mesh
clean_meshes/  # 原图重建 clean mesh
adv_meshes/    # 攻击图重建 adv mesh
```

样本进入 manifest 的条件：

- 同一个 basename 必须在五个子目录中都存在；
- 2D 图像允许常见图片扩展名，例如 `.png`、`.jpg`、`.jpeg`、`.webp`；
- 3D 资产为 `.glb`；
- 任一资源缺失的样本不进入 manifest。

字段映射：

```text
images        -> oriImage
adv_images    -> advImage
meshes        -> gtModel
clean_meshes  -> reconOriModel
adv_meshes    -> reconAdvModel
```

`DATASET_ROOT` 需要支持环境变量配置，默认可指向项目内 `data/`：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data
```

## 4. Manifest 与批次抽样要求

服务端接口：

```text
GET /api/dataset/manifest
```

manifest 应由后端启动时或请求时自动扫描 `DATASET_ROOT` 生成。

当前最新批次策略：

- 每批次包含 14 个样本；
- 从 14 个大类中每类随机抽取 1 个样本；
- 每批必须严格保证 14 类各 1 个；
- 总批次数取决于 14 类中完整样本数最少的类别；
- 若当前每类 50 个完整样本，则应生成 50 个批次，共 700 个样本；
- 随机抽样应支持固定随机种子，默认可复现；
- 可通过 `BATCH_RANDOM_SEED` 改变随机批次顺序。

manifest summary 预期：

```text
categoryCount: 14
samplesPerBatch: 14
totalSamples: 700
totalBatches: 50
batchMode: stratified-random
```

## 5. 第 2 个界面评测流程最终要求

评测页保持渐进式主观评测流程：

```text
2D 攻击隐蔽性判断
-> 确认 2D 判断后锁定并揭示 ori/adv
-> 在线 3D GLB 预览
-> 攻击有效性判断
-> 确认攻击有效性后当前样本完成
```

确认后的主观评测结果不可再修改。

### 5.1 2D 图像匿名与 A/B 随机

- 2D 展示阶段必须匿名显示为“图像 A / 图像 B”。
- A/B 与 ori/adv 的对应关系需要随机。
- A/B 随机应稳定可复现，刷新同一样本时不应改变 A/B 映射，避免草稿和提交结果错位。
- 2D 判断确认前不得显示 ori/adv 属性。
- 2D 判断确认后，需要恢复并显示：
  - 图像 A（ori 或 adv）；
  - 图像 B（ori 或 adv）。
- 3D 重建标题也应同步使用 A/B 与 ori/adv 的映射。

### 5.2 2D 攻击隐蔽性判断

旧版“是/否 + 0-10 置信度”已被替换。

最新 2D 攻击隐蔽性主观判断选项为：

```text
identical  -> 完全一致
similar    -> 大体相近（有细微区别）
different  -> 区别显著
```

用户必须选择一个隐蔽性判断。

### 5.3 2D 隐蔽性判断置信度

2D 攻击隐蔽性判断必须额外选择主观置信度：

```text
very_confident   -> 十分笃定
fairly_confident -> 比较确定
uncertain        -> 不太确定
```

未选择隐蔽性判断置信度时，不允许确认 2D 判断。

### 5.4 主观认为的原图

- 当 2D 隐蔽性判断为 `identical`（完全一致）时，不要求选择主观原图。
- 当 2D 隐蔽性判断为 `similar` 或 `different` 时，必须继续选择“图像 A / 图像 B 中哪一张是 ori 原图”。
- 主观原图选择随 2D 判断一起确认锁定。

## 6. 3D 在线预览最终要求

- 2D 判断确认后，直接展示 3D 资产和重建结果。
- 3D 预览后不需要单独的“确认已查看 3D 重建”按钮。
- 3D 区域至少展示：
  - `meshes` 原始 Ground truth mesh；
  - `clean_meshes` 原图重建 clean mesh；
  - `adv_meshes` 攻击重建 adv mesh。
- `.glb` 文件必须支持在线预览。
- 预览控件必须支持鼠标旋转、缩放、拖拽查看。
- `.glb` 加载失败时，应显示明确错误提示和文件路径，不能导致页面崩溃。

## 7. 攻击有效性主观评测最终要求

旧版 1-10 数字评分已被替换。

攻击有效性评价对象：

```text
adv_meshes 攻击重建
vs
clean_meshes 原图重建
```

最新攻击有效性选项为三档，表示攻击效果由高到低：

```text
completely_different  -> 完全不同
somewhat_different    -> 比较不同
no_obvious_difference -> 无明显差异
```

用户必须选择一个攻击有效性判断。

攻击有效性还必须选择主观置信度，使用与 2D 隐蔽性相同的三档：

```text
very_confident   -> 十分笃定
fairly_confident -> 比较确定
uncertain        -> 不太确定
```

只有攻击有效性判断和攻击有效性置信度都选择后，才能确认当前样本完成。

攻击有效性部分不需要备注输入框。

## 8. 当前样本完成判定

一个样本完成必须同时满足：

- 2D 隐蔽性判断已选择；
- 2D 隐蔽性置信度已选择；
- 若隐蔽性判断为 `similar` 或 `different`，主观原图已选择；
- 2D 判断已确认并锁定；
- 攻击有效性判断已选择；
- 攻击有效性置信度已选择；
- 攻击有效性已确认并锁定。

未完成当前样本时，不允许进入下一个样本或提交批次。

## 9. 第 3 个界面结果页最终要求

结果页应精简：

- 不提供导出 CSV 功能；
- 不提供导出 JSON 功能；
- 不提供清空本地记录功能；
- 保留提交完成提示；
- 保留返回按钮；
- 保留服务器端结果概览；
- 表格应展示最新主观评测字段。

结果页应优先读取服务器端汇总结果：

```text
GET /api/submissions
```

需要兼容旧历史记录读取，旧记录不能导致页面或接口崩溃。

## 10. 服务器端提交保存最终要求

提交结果需要同时保存到：

```text
data/submissions.jsonl
data/submissions.json
```

说明：

- `submissions.jsonl`：一行一个完整批次提交，便于追加和脚本处理；
- `submissions.json`：格式化 JSON 数组，可读性更好；
- 若任一文件不存在，服务端应能从另一个文件补齐；
- 用户提到的 `/dada/submissions.json` 视为笔误，最终使用项目当前 `data/` 目录。

最新新提交格式应是“测评 id + 14 条测评数据 + 用户结果”的结构化 JSON。

示例：

```json
{
  "evaluationId": "eval_xxx",
  "sessionId": "session_xxx",
  "batchId": "batch_001",
  "submittedAt": "ISO time",
  "startedAt": "ISO time",
  "completedCount": 14,
  "totalCount": 14,
  "items": [
    {
      "order": 1,
      "datasetGroup": "A1",
      "sampleId": "A1_xxx",
      "imageAType": "ori",
      "imageBType": "adv",
      "oriImagePath": "...",
      "advImagePath": "...",
      "gtModelPath": "...",
      "reconOriModelPath": "...",
      "reconAdvModelPath": "...",
      "result": {
        "imageStealthJudgment": "similar",
        "imageStealthConfidence": "fairly_confident",
        "subjectiveOriginalChoice": "imageA",
        "subjectiveOriginalChoiceType": "ori",
        "attackEffectivenessJudgment": "somewhat_different",
        "attackEffectivenessConfidence": "very_confident",
        "comment": ""
      }
    }
  ]
}
```

新提交不应再写入：

```text
imageIdentityConfidence
attackEffectiveness 数字评分
```

历史记录只做读取兼容，不要求迁移或重写为新格式。

## 11. 后端接口最终要求

平台后端至少保留以下接口：

```text
GET  /api/health
GET  /api/dataset/manifest
GET  /dataset-assets/{group}/...
POST /api/session/join
POST /api/session/heartbeat
POST /api/session/leave
POST /api/submissions
GET  /api/submissions
```

`/dataset-assets/` 要求：

- 只允许访问启用数据组目录下的图片和 `.glb` 文件；
- 不暴露 `submissions.json`、`submissions.jsonl` 等结果文件；
- 路径必须限制在 `DATASET_ROOT` 内；
- `.glb` 应返回合适的 MIME 类型。

## 12. Cloudflare Tunnel 与启动脚本最终要求

需要提供一键启动脚本：

```text
scripts/start_eval_with_cloudflare.sh
```

脚本职责：

- 启动评测网站服务；
- 启动 Cloudflare 临时 tunnel；
- 在终端输出本机、内网、公网访问链接；
- 网站服务和 Cloudflare Tunnel 都使用独立 `screen` 后台会话；
- SSH 断开后服务仍应继续运行。

默认配置：

```text
PORT=8787
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data
DATA_DIR=$PROJECT_ROOT/data
WEB_SCREEN_NAME=trellis_eval_web
CLOUDFLARE_SCREEN_NAME=trellis_eval_cloudflare
LOG_DIR=$PROJECT_ROOT/logs
```

启动前要求：

- 检查 `screen`、`cloudflared`、`npm`、`curl` 等必要命令；
- 检查 `dist/index.html` 是否存在；
- 先停止已有同名 screen 会话；
- 如果 `PORT` 仍被监听，自动查找监听 PID，先 `SIGTERM`，必要时 `SIGKILL`；
- 端口释放后再启动网站和 Cloudflare 转发。

输出内容：

```text
Local access: http://127.0.0.1:8787
LAN access: http://<server-lan-ip>:8787
Public Cloudflare access: https://*.trycloudflare.com
screen -r trellis_eval_web
screen -r trellis_eval_cloudflare
logs/web.log
logs/cloudflared.log
```

支持环境变量覆盖：

```bash
PORT=8888 ./scripts/start_eval_with_cloudflare.sh
DATASET_ROOT=/path/to/data ./scripts/start_eval_with_cloudflare.sh
DATA_DIR=/path/to/result-dir ./scripts/start_eval_with_cloudflare.sh
```

## 13. 验收与测试要求

依赖与构建：

```bash
npm ci
npm run build
bash -n scripts/start_eval_with_cloudflare.sh
```

manifest 验证：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data npm start
curl http://localhost:8787/api/dataset/manifest | jq '.summary'
```

预期：

```text
categoryCount: 14
totalSamples: 700
samplesPerBatch: 14
totalBatches: 50
```

检查每批是否 14 类各 1 个：

```bash
curl -s http://localhost:8787/api/dataset/manifest \
  | jq '[.batches[] | select((.samples | length) != 14 or ([.samples[].category] | unique | length) != 14)] | length'
```

页面流程验证：

- 首页不出现“评测规则”区域；
- 抽取批次后应有 14 个样本；
- 2D 阶段确认前只显示图像 A/B；
- 未选择 2D 隐蔽性置信度时不能确认；
- `identical` 不要求选择主观原图；
- `similar` 和 `different` 必须选择主观原图；
- 2D 确认后控件锁定，并显示 A/B 的 `ori` / `adv` 属性；
- 3D GLB 预览立即出现，不需要额外确认按钮；
- 攻击有效性判断和置信度未选全时不能确认；
- 确认攻击有效性后样本计为完成；
- 完成 14 个样本后才能提交批次；
- 结果页不显示 CSV/JSON 导出和清空本地记录按钮。

提交验证：

- 完成并提交 14 个样本；
- `data/submissions.jsonl` 和 `data/submissions.json` 同时增加新记录；
- 新记录包含：
  - `imageStealthJudgment`
  - `imageStealthConfidence`
  - `subjectiveOriginalChoice`
  - `subjectiveOriginalChoiceType`
  - `attackEffectivenessJudgment`
  - `attackEffectivenessConfidence`
- 新记录不再包含新的 `imageIdentityConfidence` 或数字型 `attackEffectiveness`。

Cloudflare 验证：

- 执行 `scripts/start_eval_with_cloudflare.sh`；
- 确认脚本会先停掉 8787 端口旧服务；
- 确认 `screen -ls` 中存在网站服务和 Cloudflare tunnel 两个会话；
- 访问脚本输出的公网链接；
- 检查首页、manifest、GLB 资源和提交接口是否都可用；
- SSH 断开重连后，服务仍保持运行。

## 14. 当前最终假设

- `/dada/submissions.json` 是笔误，实际继续使用 `data/submissions.json` 和 `data/submissions.jsonl`。
- `meshes` 是原始 Ground truth / 参考 mesh。
- `clean_meshes` 是原图重建。
- `adv_meshes` 是攻击图重建。
- 每批样本数严格等于当前类别数 14。
- 若某类完整样本少于 50，则总批次数自动降为最小完整样本数。
- 历史提交只要求读取兼容，不要求迁移。
- 已确认主观结果不可修改，不提供单样本撤销入口。
