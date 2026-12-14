---
name: series-figure-style
description: 统一科研系列示意图/流程图的素材复用、对象画法、图标、配色、字体和线宽，并在新增或替换图稿时继承已确认规则；以输入图稿和参考样式为事实来源，调用生图模型生成/编辑草稿或素材，交付真实可编辑 SVG、由该 SVG 渲染的 PNG、素材到图稿/阶段映射、style_config、内容台账、生成日志和结构/哈希审计。适用于 scientific figure series、系列图风格统一、asset/style reuse、参考图迁移及 /input/case.json + task.md 案例。不用于论文转 PPT、实验数据/显微证据生成、定量图重绘、凭空补科学内容，或以整页栅格嵌入冒充可编辑 SVG。
---

# 科研系列图素材与风格统一（内容锁定 · 模型草稿 · SVG 交付）

## 适用边界

输入是一组已有或待增补的图稿、对象说明、指定素材、参考图或明确样式。任务是复用正确素材并统一视觉系统，同时保持原科学内容、布局方向、拓扑和节点数。新增图沿用确认的 asset map 与 style config。

不把生成图当作实验证据，不改轴、单位、数值、比例尺或显微内容，不自行发明对象。定量数据图应回到原始数据绘制；论文/PPT 组织不属于本 Skill。无法精确重建为 SVG 的栅格案例必须 partial，不能仅交模型 PNG 或把 PNG 整页包进 SVG。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测中 `/skills/weekly-skill`）。依赖见 `requirements.txt`，不隐式安装软件或读取/输出 Token。

### 0. 读取实际案例与契约

读取 `/input/case.json`、`/input/task.md`、全部图稿/素材/参考图和 `environment/resources.yaml`。先运行：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_series.py --input-dir /input --out /app/work/input_inventory.json
```

按案例记录：每图数量与文件名、指定对象/素材及使用次数、待新增/替换部分、必须保留的文字、布局方向、节点数、参考样式优先级、SVG/PNG 尺寸及 output_contract。题面与参考图冲突时以题面明确约束为准并记录。

### 1. 锁定内容台账和映射

在 `/app/work/content_ledger.json` 为每图记录源路径/SHA256、科学对象、文字原文、节点清单、方向、几何/拓扑和允许修改的属性。区分：

- **不可变**：科学标签、对象身份和数量、连接关系、布局方向、节点数、数据/证据区域；
- **可变**：字体、字号层级、角色颜色、线宽/线帽、圆角、指定 image 节点的素材字节；
- **待确认**：模型草稿引入的任何新对象、文本、渐变、阴影、水印或布局偏移。

建立 asset-to-figure/stage 映射。相同语义对象使用同一 asset_id 和同一文件字节，不用“看起来相似”的另一张图替代。没有明确映射依据时不得猜用素材。

### 2. 从参考图提取可复用样式

在计划中固定 `style_config`：字体族、标题/标签/注释字号与字重、语义角色色、旧色到新色映射、描边宽度/线帽/连接、背景，以及必要的圆角/光照/视角规则。色值和字体优先取实际参考，不写空泛“顶刊风”“去 AI 味”。

字体必须在运行环境可用；文本保留 `<text>/<tspan>`，不转曲冒充可编辑。定量含义的颜色不能只因美观交换。配置字段见 `references/style-schema.md`。

### 3. 调用生图模型生成素材或视觉草稿

必须实际使用环境提供的图像生成/编辑工具，而非只给建议。完整规则与提示模板见 `references/model-workflow.md`。

- **编辑已有图**：reference_images 第一张放当前原图，第二张放已确认风格参考，再加入本图指定素材；不要塞入无关图。
- **新增图**：参考同系列已确认图和所需素材，明确对象及数量、阶段映射、横向/纵向、节点数、精确文字、配色/字体/线宽，以及“不得新增节点、标签、渐变、水印”。
- **生成可复用素材**：优先单个对象、无文字、统一视角/光照/背景；保存到 /app/work/assets，记录模型、提示、参考路径、输出路径和实际状态。
- 每次生成后必须查看图像。检查科学对象、数量、文字、布局、素材身份、额外元素和水印；不合格就定向编辑。两轮同类失败后用 SVG 确定性路径或标 partial，不无限重试。

模型输出是待审草稿。最终 PNG 不能替代 SVG 渲染预览，模型也不能被信任来自动保留科学文字。

### 4. 编译可编辑 SVG

已有 SVG 直接按统一计划编译：

```bash
python $SKILL/scripts/compile_series.py \
  --plan /app/work/series_plan.json --outdir /app/output
```

编译器只修改属性：字体/角色样式、旧色映射、已有描边属性及映射 image 节点的 href。它不增删节点，不改文字、几何、ID、viewBox 或方向；素材以 data URI 嵌入并保留原始 SHA256，同时复制到 output/assets。

栅格输入或模型新增图需要先由 Agent 按内容台账重建为真正矢量 SVG，再编译。允许嵌入指定科研素材位图，但不得把整张模型 PNG 作为唯一图面。若节点数/科学内容不能精确核对，交付草稿并标 partial。

### 5. 从交付 SVG 生成真实预览并审计

```bash
python $SKILL/scripts/render_preview.py --outdir /app/output --scale 2
python $SKILL/scripts/audit_series.py \
  --plan /app/work/series_plan.json --outdir /app/output
```

预览依次尝试 CairoSVG、rsvg-convert、Chromium/Chrome/Edge headless，不隐式安装。没有渲染器就明确失败，不把生图 PNG 冒充 SVG 预览。

审计逐图比较源/输出的元素标签、ID、文本、几何和节点数，解码嵌入素材并核对字节 SHA256，检查指定素材次数、字体一致性、允许色板和真实 PNG 尺寸。自动通过不证明模型素材语义正确。

必须逐张查看 PNG，并并排比较系列：对象/素材是否用对、科学内容是否完整、字体/配色/图标/描边是否一致、方向/节点是否保持、是否裁切或有额外水印。失败则回到具体阶段修复；无法消除的限制写入 result.json。

### 6. 交付与结果元数据

尽早保存 /app/output，至少包括：

- 每图真实 `<figure>.svg` 和由该 SVG 渲染的 `<figure>.png`；
- `style_config.json`、`asset_map.json`、`content_ledger.json`；
- `input_inventory.json`、`manifest.json`、`series_audit.json`；
- `generation_log.json`：真实模型调用/参考/输出/检查状态，不含凭据；
- `render_log.json`、`run_log.json` 和必要草稿/限制说明。

按 output_contract 填真实路径、状态和限制：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

result.json 含 case_id 和全部原契约字段。status 只能 success/partial/failed；缺图、预览未渲染、素材语义未确认或水印未满足案例要求时不得报完整成功。

## 异常处理

| 情况 | 处置 |
|---|---|
| 输入缺失、损坏、SVG XML 错误 | 记录具体文件和解析错误；其他图继续，整体 partial/failed |
| 指定素材不存在或数量不符 | 不找相似图顶替；映射失败并列出缺项 |
| SVG ID 重复/映射目标不是 image | 拒绝该图编译，保留原文件和错误定位 |
| 节点、文本、几何或方向被改 | 审计失败；回到源 SVG，只重做允许的样式属性 |
| 模型改字、增删对象、换布局 | 草稿不合格；定向编辑或矢量重建，不直接交付 |
| 水印/额外渐变两轮仍存在 | 不宣称满足约束；采用确定性 SVG 或标 partial |
| 字体缺失/乱码 | 选择实际安装字体并记录；查看 PNG，未确认不报成功 |
| 无 SVG 渲染器/浏览器失败 | 保留 SVG 和配置，记录真实日志；PNG 预览未完成 |
| 非授权颜色或字体混入 | 按节点审计定位，更新映射或移除不规范样式 |
| 栅格图无法精确矢量化 | 交草稿与可复用配置，明确 editable SVG 未完成 |

## 资源与最小示例

- `scripts/inspect_series.py`、`compile_series.py`、`render_preview.py`、`audit_series.py`、`build_result.py`、`selftest.py`
- `references/style-schema.md`：计划、角色和素材映射格式。
- `references/model-workflow.md`：生图调用、提示、生成日志和视觉复核。
- `references/runtime-contract.md`：Harbor 交付与预算。
- `examples/`：人工合成 SVG、细胞素材、计划和文本示意输出；不是正式案例答案。

```bash
python scripts/selftest.py
python scripts/inspect_series.py --input-dir examples/input --out /tmp/series_inventory.json
python scripts/compile_series.py --plan examples/example_plan.json --outdir /tmp/series_output
python scripts/render_preview.py --outdir /tmp/series_output --scale 2
python scripts/audit_series.py --plan examples/example_plan.json --outdir /tmp/series_output
```

提交包仅含文本（SVG 示例允许）；运行时生成 PNG 等二进制产物。
