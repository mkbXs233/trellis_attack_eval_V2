# Trellis Adversarial Attack Evaluation Platform

用于评估 Trellis 单图 3D 重建流程中对抗攻击效果的在线主观评测平台。当前版本从服务端 `DATASET_ROOT` 自动扫描真实数据集，不再使用前端 mock 批次。

## 1. 主要功能

- 后端自动扫描 `DATASET_ROOT` 下的 `A1` 到 `A10`、`B1` 到 `B4` 数据组目录。
- 自动生成真实样本 manifest：`GET /api/dataset/manifest`。
- 前端从 manifest 读取真实样本、图片和 `.glb` 路径。
- 数据集资源通过同源受限路由 `/dataset-assets/...` 访问，不复制进 `src`。
- 每个批次按 14 个数据组分层随机抽取：`A1-A10`、`B1-B4` 每组各 1 个样本。
- 保留渐进式评测流程：先确认 2D 攻击隐蔽性判断和置信度，再展示 3D GLB 在线预览并直接进行攻击有效性判断和置信度选择。
- 3D 预览使用 `<model-viewer>`，支持鼠标拖拽旋转、缩放和重置视角。
- GLB 或图片加载失败时显示明确错误提示和资源路径，不会导致页面崩溃。
- 用户提交结果同时写入服务器端 `submissions.jsonl` 和 `submissions.json`，结果页优先读取服务器端汇总结果。

## 2. 数据集目录

通过环境变量指定真实数据根目录：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data
```

后端会扫描目录名前缀：

```text
A1* ... A10*
B1* ... B4*
```

当前推荐结构：

```text
DATASET_ROOT/
  A1_industrial_parts/
    images/
      <sample-id>.png          # ori 原图
    adv_images/
      <sample-id>.png          # adv 对抗图
    meshes/
      <sample-id>.glb          # 原始参考资产
    clean_meshes/
      <sample-id>.glb          # 原图重建
    adv_meshes/
      <sample-id>.glb          # 攻击图重建
  A2_furniture/
    images/ adv_images/ meshes/ clean_meshes/ adv_meshes/
  ...
  B4_sculpture/
    images/ adv_images/ meshes/ clean_meshes/ adv_meshes/
```

后端会按相同 basename 严格匹配五类资源；缺少任一资源的样本不会进入 manifest。

## 3. 启动

首次安装和构建：

```bash
npm ci
npm run build
```

启动完整在线版：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data npm start
```

打开：

```text
http://localhost:8787
```

可选环境变量：

```bash
PORT=8787
MAX_CONCURRENT_USERS=99
SESSION_TTL_MS=180000
BATCH_RANDOM_SEED=trellis-attack-eval-v2
DATA_DIR=/path/to/result-dir
DATASET_ROOT=/path/to/data
DATASET_ASSET_BASE_URL=https://cdn.example.com/dataset-assets
```

`BATCH_RANDOM_SEED` 用于控制每组内部随机洗牌顺序，默认固定可复现；`DATA_DIR` 用于保存 `submissions.jsonl` 和 `submissions.json`，默认是项目内 `data/`。`DATASET_ASSET_BASE_URL` 用于把 manifest 中的图片和 GLB URL 改成 CDN 绝对地址；不设置时继续使用同源 `/dataset-assets/...`。

## 4. Cloudflare Tunnel

一键启动评测网站和 Cloudflare 临时公网转发：

```bash
chmod +x scripts/start_eval_with_cloudflare.sh
./scripts/start_eval_with_cloudflare.sh
```

脚本会先停止同名 `screen` 会话，并自动释放 `PORT` 上已有旧监听进程；随后把网站服务和 Cloudflare Tunnel 分别放入 `screen` 后台会话，即使 SSH 断开也会继续运行。启动成功后终端会输出本机访问、内网访问和 `https://*.trycloudflare.com` 公网访问链接。

可用环境变量覆盖默认配置：

```bash
PORT=8888 ./scripts/start_eval_with_cloudflare.sh
DATASET_ROOT=/path/to/data ./scripts/start_eval_with_cloudflare.sh
DATA_DIR=/path/to/result-dir ./scripts/start_eval_with_cloudflare.sh
DATASET_ASSET_BASE_URL=https://cdn.example.com/dataset-assets ./scripts/start_eval_with_cloudflare.sh
```

中国大陆用户评测时，建议必须配置 `DATASET_ASSET_BASE_URL`，并把图片和 `.glb` 静态资源放到大陆或香港可用的对象存储/CDN。Cloudflare 临时 Tunnel 只适合承载页面、API 和提交请求；若不设置 CDN，数十到数百 MB 的 GLB 会继续通过 `trycloudflare.com` 传输，可能很慢或被中断。

查看后台服务：

```bash
screen -ls
screen -r trellis_eval_web
screen -r trellis_eval_cloudflare
```

停止后台服务：

```bash
screen -S trellis_eval_web -X quit
screen -S trellis_eval_cloudflare -X quit
```

脚本日志默认写入：

```text
logs/web.log
logs/cloudflared.log
```

未配置 CDN 时，前端、API 和 `/dataset-assets/` 都使用同源相对路径，不需要额外修改前端配置。配置 `DATASET_ASSET_BASE_URL` 后，页面和 API 仍走 Cloudflare URL，图片和 GLB 会直接从 CDN 域名加载。

## 5. API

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

`/dataset-assets/` 只允许访问启用数据组目录中的图片和 `.glb` 文件，避免把 `submissions.jsonl`、`submissions.json` 作为静态文件暴露。

## 6. CDN 静态资源准备与校验

生成 CDN 上传清单：

```bash
npm run cdn:manifest -- --base-url https://cdn.example.com/dataset-assets --output cdn-assets.json
```

清单只包含 `A1-A10`、`B1-B4` 这 14 个启用数据组中实际进入批次的图片和 GLB，不包含 `_sheets`、`blend_experiment`、`submissions.json` 或 `submissions.jsonl`。上传到 CDN 时需要保持相对路径不变，例如：

```text
data/A1_industrial_parts/meshes/xxx.glb
-> https://cdn.example.com/dataset-assets/A1_industrial_parts/meshes/xxx.glb
```

抽样校验 CDN：

```bash
npm run cdn:validate -- --base-url https://cdn.example.com/dataset-assets --sample 24
```

全量校验 CDN：

```bash
npm run cdn:validate -- --base-url https://cdn.example.com/dataset-assets --all
```

校验会检查 `HEAD` 状态、`Content-Type`、`Content-Length`、长期缓存头、CORS 和 `Accept-Ranges: bytes`。`.glb` 应返回 `model/gltf-binary`，并建议 `Cache-Control: public, max-age=31536000, immutable`。

## 7. 评测流程

每个批次包含 14 个样本，来自 `A1-A10`、`B1-B4` 共 14 个数据组，每组恰好 1 个。总批次数等于样本数最少的数据组数量；当前每组 50 个样本时会生成 50 个批次。

1. 展示图像 A 和图像 B，确认前不显示真实 `ori` / `adv` 标签。
2. 用户从“完全一致 / 大体相近（有细微区别） / 区别显著”三档中选择 2D 攻击隐蔽性判断。
3. 用户从“十分笃定 / 比较确定 / 不太确定”三档中选择隐蔽性判断置信度。
4. 如果选择“大体相近（有细微区别）”或“区别显著”，用户必须选择主观认为的 ori 原图。
5. 用户点击“确认 2D 判断”，该阶段结果锁定，并显示图像 A/B 的 `ori` / `adv` 属性。
6. 展示原始参考资产、图像 A 对应 3D 重建、图像 B 对应 3D 重建。
7. 3D 预览后不需要额外确认，攻击有效性判断立即显示。
8. 用户从“完全不同 / 比较不同 / 无明显差异”三档中评价 adv_meshes 攻击重建与 clean_meshes 原图重建的差异，并选择攻击有效性判断置信度。
9. 用户点击“确认攻击有效性判断”完成当前样本。

## 8. 保存格式

结果页不再提供 CSV/JSON 导出，也不提供清空本地记录按钮。服务器端结果默认同时写入：

```text
data/submissions.jsonl
data/submissions.json
```

`submissions.jsonl` 是一行一个完整测评批次，适合脚本追加处理；`submissions.json` 是格式化后的 JSON 数组，可读性更好。后续新提交会同时写入两者；若任一文件不存在，服务端会从另一个文件补齐。

```json
[
  {
    "evaluationId": "eval_xxx",
    "sessionId": "session_xxx",
    "batchId": "batch_001",
    "submittedAt": "ISO time",
    "items": [
      {
        "order": 1,
        "datasetGroup": "A1",
        "sampleId": "A1_xxx",
        "oriImagePath": "...",
        "advImagePath": "...",
        "reconOriModelPath": "...",
        "reconAdvModelPath": "...",
        "result": {
          "imageStealthJudgment": "similar",
          "imageStealthConfidence": "fairly_confident",
          "subjectiveOriginalChoice": null,
          "subjectiveOriginalChoiceType": null,
          "attackEffectivenessJudgment": "somewhat_different",
          "attackEffectivenessConfidence": "very_confident",
          "comment": ""
        }
      }
    ]
  }
]
```

## 9. 测试真实数据是否加载成功

启动服务：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data npm start
```

检查 manifest：

```bash
curl http://localhost:8787/api/dataset/manifest | jq '.summary, .groups[0], .batches[0].samples[0].files'
```

当前完整真实数据集应显示：

```text
categoryCount: 14
totalSamples: 700
samplesPerBatch: 14
totalBatches: 50
batchMode: stratified-random
```

检查每个批次是否都包含 14 个类别各 1 个：

```bash
curl -s http://localhost:8787/api/dataset/manifest \
  | jq '[.batches[] | select((.samples | length) != 14 or ([.samples[].category] | unique | length) != 14)] | length'
```

检查静态资源：

```bash
curl -I "http://localhost:8787/dataset-assets/A1_industrial_parts/images/0385f959cec54792a1ef8bc2a5c2d237.png"
curl -I "http://localhost:8787/dataset-assets/A1_industrial_parts/adv_images/0385f959cec54792a1ef8bc2a5c2d237.png"
curl -I "http://localhost:8787/dataset-assets/A1_industrial_parts/meshes/0385f959cec54792a1ef8bc2a5c2d237.glb"
curl -I "http://localhost:8787/dataset-assets/A1_industrial_parts/clean_meshes/0385f959cec54792a1ef8bc2a5c2d237.glb"
curl -I "http://localhost:8787/dataset-assets/A1_industrial_parts/adv_meshes/0385f959cec54792a1ef8bc2a5c2d237.glb"
```

页面测试：

1. 打开首页并随机抽取批次。
2. 确认 2D 图片来自 `/dataset-assets/`。
3. 完成 2D 判断后检查 A/B 是否显示 `ori` / `adv`。
4. 进入 3D 阶段后拖拽、缩放 GLB 预览。
5. 完成 2D 确认后无需点击额外 3D 确认按钮，攻击有效性判断应立即显示。
6. 完成判断和置信度选择并提交批次。
7. 若配置了 `DATASET_ASSET_BASE_URL`，浏览器 Network 中图片和 `.glb` 请求 host 应为 CDN 域名，而不是 `*.trycloudflare.com`。

## 10. 查看服务器端汇总结果

结果页会优先读取服务器端：

```text
GET /api/submissions
```

命令行查看：

```bash
curl http://localhost:8787/api/submissions | jq '.submissions | length'
tail -n 1 data/submissions.jsonl
jq '.[-1]' data/submissions.json
```

如果设置了 `DATA_DIR=/path/to/result-dir`，请查看对应目录下的 `submissions.jsonl` 和 `submissions.json`。

## 11. 开发模式

开发时同时启动 Node API 和 Vite：

```bash
DATASET_ROOT=/home/paper/gitclone/TRELLIS/trellis-attack-eval_v2/data npm start
VITE_API_BASE_URL=http://localhost:8787 npm run dev
```

Vite 页面：

```text
http://localhost:5173
```

## 12. 项目结构

```text
src/
  api/
    datasetApi.ts
    ratingApi.ts
    serverApi.ts
  components/
    ImageComparePanel.tsx
    ModelViewer.tsx
    RatingPanel.tsx
    SampleCard.tsx
    BatchSummary.tsx
  types/
    dataset.ts
    rating.ts
  utils/
    imageLayout.ts
    rating.ts
    storage.ts
server/
  index.js
  datasetManifest.js
public/
  placeholder/
```

## 13. 生产建议

- 99 人同时访问时，建议至少使用 2 核 4GB 云服务器。
- 如果 GLB 文件较大，建议将 `DATASET_ROOT` 放在高速磁盘，并通过 `DATASET_ASSET_BASE_URL` 指向对象存储/CDN。
- 定期备份 `submissions.jsonl` 和 `submissions.json`，或改接 MySQL/PostgreSQL。
- 正式实验建议固定 batch 分配策略，并记录用户 ID、评测时间、设备信息和重复样本一致性检查。
