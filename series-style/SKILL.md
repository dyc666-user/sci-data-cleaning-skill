---
name: series-figure-style
description: 统一科研系列示意图/流程图的素材复用、对象画法、图标、配色、字体和线宽，并在新增或替换图稿时继承已确认规则；以输入图稿和参考样式为事实来源，调用生图模型生成/编辑草稿或素材，交付真实可编辑 SVG、由该 SVG 渲染的 PNG、素材到图稿/阶段映射、style_config、内容台账、生成日志和结构/哈希审计。适用于 scientific figure series、系列图风格统一、asset/style reuse、参考图迁移及 /input/case.json + task.md 案例。不用于论文转 PPT、实验数据/显微证据生成、定量图重绘、凭空补科学内容，或以整页栅格嵌入冒充可编辑 SVG。
---

# 科研系列图素材与风格统一（内容锁定 · 模型草稿 · SVG 交付）

## 适用边界

输入是一组已有或待增补的图稿、对象说明、指定素材、参考图或明确样式。任务是复用正确素材并统一视觉系统，同时保持原科学内容、布局方向、拓扑和节点数。新增图沿用确认的 asset map 与 style config。

不把生成图当作实验证据，不改轴、单位、数值、比例尺或显微内容，不自行发明对象。定量数据图应回到原始数据绘制；论文/PPT 组织不属于本 Skill。无法精确重建为 SVG 的栅格案例必须 partial，不能仅交模型 PNG 或把 PNG 整页包进 SVG。

## 执行原则（先确定后统一）

1. **内容优先于风格**：先完整记录每图必须保留的科学内容，再做任何样式修改；编译器与审计脚本保证结构不被改动。
2. **确定性优先于生成**：已有 SVG 的样式统一走编译器（零模型调用、零风险）；生图模型只用于素材生成和新增/替换图的视觉草稿。
3. **脚本零硬依赖**：全部脚本仅用 Python 标准库；图像元数据用 imgmeta.py，PNG 预览渲染链为 CairoSVG → rsvg-convert → 无头浏览器 → 内置回退光栅化器 svg_raster.py（近似渲染，真实写出 PNG 并在 render_log 标注局限）。不隐式安装任何软件。
4. **预算内交付出处**：每完成一步就保存产物；模型重试同类问题最多两轮，之后回退确定性路径或标 partial。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测中 `/skills/weekly-skill`）。中间文件放 `/app/work`，最终结果放 `/app/output`。

### 0. 读取案例与契约（只读输入）

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_series.py --input-dir /input --out /app/work/input_inventory.json
```

记录：每图文件名、指定对象/素材及数量、待新增/替换部分、必须保留的文字、布局方向、节点数、参考样式优先级、尺寸要求和 output_contract。题面与参考图冲突时以题面明确约束为准并记录。

### 1. 生成计划草稿并修订

```bash
python $SKILL/scripts/make_plan.py --case /input/case.json \
  --inventory /app/work/input_inventory.json --out /app/work/series_plan.json
```

make_plan 自动完成机械部分：图稿清单（绝对路径）、素材候选与名称匹配的 image 节点映射骨架、跨图众数字体、近似色归并的 color_map、常见 class 的角色初值、case 文本中明确颜色的样式线索。**草稿不是答案**：按 case 的参考样式修订 font_family、palette/color_map、roles、stage 与每处映射；只使用 case 指定的素材，未指定的候选不映射。字段格式见 `references/style-schema.md`。

同时建立 `/app/work/content_ledger.json`：每图的源路径/SHA256、科学对象、文字原文、节点清单、方向、允许修改的属性。区分**不可变**（科学标签、对象身份与数量、连接关系、布局方向、节点数、数据/证据区域）、**可变**（字体、角色色、线宽、圆角、指定 image 节点的素材字节）与**待确认**（模型草稿引入的任何新对象、文本、渐变、阴影、水印）。

### 2. 按案例类型分流

- **A. 已有 SVG 统一风格**（最常见）：直接进第 3 步编译，不需要生图模型。
- **B. 新增图**：按 `references/model-workflow.md` 调用生图模型，用同系列已确认图 + 指定素材做参考，得到视觉草稿；然后按内容台账把草稿重建为真正矢量 SVG（文本用 `<text>`，节点数/文字/方向与原要求一致），作为新 figure 纳入计划再编译。科学文字绝不信模型拼写。
- **C. 替换图**：同 B，但被替换图的不可变内容（对象、数量、文字、方向）必须与新图逐项对应。
- **D. 栅格输入图**：先用生图/参考样式做视觉草稿，再人工重建为可编辑 SVG；无法精确重建时交草稿与配置并标 partial，不整页嵌入位图。

### 3. 编译可编辑 SVG

```bash
python $SKILL/scripts/compile_series.py \
  --plan /app/work/series_plan.json --outdir /app/output
```

编译器只修改属性：字体/角色样式、旧色映射、已有描边属性及映射 image 节点的 href。它不增删节点，不改文字、几何、ID、viewBox 或方向；素材以 data URI 嵌入并保留原始 SHA256，同时复制到 output/assets。相同语义对象使用同一 asset_id 和同一文件字节。

### 4. 渲染真实 PNG 预览并审计

```bash
python $SKILL/scripts/render_preview.py --outdir /app/output --scale 2
python $SKILL/scripts/audit_series.py \
  --plan /app/work/series_plan.json --outdir /app/output
```

预览依次尝试 CairoSVG、rsvg-convert、无头浏览器、内置回退光栅化器；渲染器与实际局限写入 render_log.json。审计逐图比较源/输出的元素标签、ID、文本、几何和节点数，解码嵌入素材核对字节 SHA256，检查指定素材次数、字体一致性、允许色板和真实 PNG 尺寸。

必须逐张查看 PNG 并并排比较系列：对象/素材是否用对、科学内容是否完整、字体/配色/图标/描边是否一致、方向/节点是否保持、是否裁切或有额外水印。失败回到具体阶段修复；无法消除的限制写入 result.json。

### 5. 交付与 result.json

output 至少包含：每图真实 `<figure>.svg` 与对应 `<figure>.png`；`style_config.json`、`asset_map.json`、`content_ledger.json`、`input_inventory.json`、`manifest.json`、`series_audit.json`、`generation_log.json`、`render_log.json`、`run_log.json`。

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --auto \
  --outdir /app/output --out /app/output/result.json
```

`--auto` 从 manifest/审计产物预填 figures、配置文件路径与 status；output_contract 声明而缺失的字段会被脚本明确列出，补齐后再运行。status 只能 success/partial/failed；缺图、预览未渲染、素材语义未确认或水印未满足案例要求时不得报完整成功。

## 异常处理

| 情况 | 处置 |
|---|---|
| 输入缺失、损坏、SVG XML 错误 | 记录具体文件和解析错误；其他图继续，整体 partial/failed |
| 指定素材不存在或数量不符 | 不找相似图顶替；映射失败并列出缺项 |
| SVG ID 重复/映射目标不是 image | 拒绝该图编译，保留原文件和错误定位 |
| 节点、文本、几何或方向被改 | 审计失败；回到源 SVG，只重做允许的样式属性 |
| 模型改字、增删对象、换布局 | 草稿不合格；定向编辑或矢量重建，不直接交付 |
| 水印/额外渐变两轮仍存在 | 不宣称满足约束；采用确定性 SVG 或标 partial |
| 无任何 SVG 渲染器 | 内置回退光栅化器仍写出真实 PNG，并在 render_log 标注近似局限 |
| 非授权颜色或字体混入 | 按节点审计定位，更新映射或移除不规范样式 |
| 栅格图无法精确矢量化 | 交草稿与可复用配置，明确 editable SVG 未完成 |

## 资源与最小示例

- `scripts/inspect_series.py`、`make_plan.py`、`compile_series.py`、`render_preview.py`、`audit_series.py`、`build_result.py`、`selftest.py`，以及 `imgmeta.py`、`svg_raster.py`、`font_data.py` 三个零依赖支撑模块。
- `references/style-schema.md`：计划、角色和素材映射格式。
- `references/model-workflow.md`：生图调用、提示、生成日志和视觉复核。
- `references/runtime-contract.md`：Harbor 交付与预算。
- `examples/`：人工合成 SVG、细胞素材、计划和文本示意输出；不是正式案例答案。

```bash
python scripts/selftest.py
python scripts/inspect_series.py --input-dir examples/input --out /tmp/series_inventory.json
python scripts/make_plan.py --case examples/example_case.json --inventory /tmp/series_inventory.json --out /tmp/series_plan.json
python scripts/compile_series.py --plan examples/example_plan.json --outdir /tmp/series_output
python scripts/render_preview.py --outdir /tmp/series_output --scale 2
python scripts/audit_series.py --plan examples/example_plan.json --outdir /tmp/series_output
```

提交包仅含文本（SVG 示例允许）；运行时生成 PNG 等二进制产物。
