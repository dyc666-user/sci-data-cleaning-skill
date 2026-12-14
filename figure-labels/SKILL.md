---
name: scientific-figure-labels
description: 按给定正确文字或已确认中英对照表修正科研 SVG/示意图标签，处理错字、科学符号、单位、长标签换行及中文/英文/中英双语排版；以真实字体字形覆盖和文本测量调整字号、位置与行距，保留非目标图形、颜色、连接和文本，交付可编辑 SVG、真实 PNG、label_map、逐标签语言/布局核对、生成日志和 result.json。适用于 scientific figure text correction、bilingual labels、中英双语图稿、长标签重排及 /input/case.json + task.md 案例。不用于论文转 PPT、自行翻译术语、删限定语凑空间、实验图像生成或把模型 OCR/拼写当作准确文本。
---

# 科研绘图文字修正与中英双语排版（准确文本 · 语言锁定 · 非目标不变）

## 适用边界

输入给出原图、目标标签/位置、准确替换文字或中英对照、目标语言及字体要求。只处理给定中英文本，不自行决定科学翻译，不因用户用中文提问就把英文图改成中文，不额外生成未要求的语言版本。

非目标图形、颜色、指示关系、数字、符号和单位保持不变。长标签可以换行、调整字号/位置，但不能删除科学限定语。定量数据图应回源数据修改，实验图像不能用生成图替代。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测中 `/skills/weekly-skill`）。依赖见 `requirements.txt`，不隐式安装软件或输出凭据。

### 0. 读取案例与全部标签

读取 `/input/case.json`、`/input/task.md`、原图、替换表、目标语言和 output_contract：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_labels.py --input-dir /input --out /app/work/input_inventory.json
```

逐图记录输出语言 `en`、`zh` 或 `bilingual`，以及每个 text 节点的 ID、原文、x/y、字体和符号。没有 ID 的 SVG 先由 Agent 按源结构添加稳定 ID 并保存工作副本；不能靠模糊 OCR 猜目标。

### 1. 建立准确标签台账

从输入逐项抄写，不自行翻译或“纠正”给定术语：

- node_id、expected_text（源全文精确匹配）；
- 每个逻辑语言的完整 text 与 lang；
- 保留的大小写、希腊字母、上下标、数字、单位和标点；
- 目标语言版本与允许的安全排版框；
- 非目标文字：numeric/symbol 等 neutral_node_ids，或 approved_unedited 及理由。

双语不等于逐字对译，也不等于所有符号都要翻译成另一种形式。输入只要求一个标签双语时，不擅自改其他标签。

### 2. 选择文字修正路径

**已有 SVG 优先确定性编辑。** 编写 `label_plan.json`，每个 edit 指定 expected_text、labels、box、字号范围、行距、锚点和字体；格式见 `references/label-plan.md`。

**栅格图或必须生图的案例。** 实际调用环境提供的图像生成/编辑工具，以原图为第一参考，写清准确文本、目标语言、非目标图形、布局和禁止新增内容。模型输出仅为草稿，必须逐字复核；若要求可编辑 SVG，按台账重建文本层，不得把整页 PNG 包进 SVG。无法保证非目标图形时标 partial。

提示规则与生成日志见 `references/typography.md`。模型拼写、OCR 和翻译都不能替代给定文本。

### 3. 测量字形并执行排版

```bash
python $SKILL/scripts/edit_labels.py \
  --plan /app/work/label_plan.json --outdir /app/output
```

编辑器只修改声明的 text 节点：

1. expected_text 不完全一致即失败，避免改错对象；
2. 用真实字体 cmap 检查中文、英文、希腊字母和符号，缺字不静默替换；
3. 在 box 内按词/中文字符换行，从声明字号逐级下降，保留所有文字；
4. 每个视觉行使用 `<tspan>`，写 xml:lang/data-lang、绝对 x/y 和实际字号；双语可给第二语言 scale；
5. 保留目标文字的颜色、字重等未声明属性，非目标 XML 元素和属性不改。

低于 min_font_size 或无法放入安全框时失败，不删字、不缩成不可读微字。box 必须避开 protected_boxes；标签框不得相互重叠或超出画布。

### 4. 从交付 SVG 渲染并逐标签审计

```bash
python $SKILL/scripts/render_preview.py --outdir /app/output --scale 2
python $SKILL/scripts/audit_labels.py \
  --plan /app/work/label_plan.json --outdir /app/output
```

预览使用 CairoSVG、rsvg-convert 或 Chromium/Chrome/Edge headless；没有渲染器就保留 SVG 并明确失败，不能用模型图代替。

`label_check.json` 检查：

- 每个语言逻辑文本经去排版空白后与给定文本完全一致；
- en 无中文，zh 标签为中文，bilingual 每个目标同时含中文和英文；
- 所有未编辑文本均已标记 neutral 或 approved_unedited；
- 字号/文本框、标签间重叠、保护图形和画布边界；
- 非目标 XML 标签、属性、文本、颜色和连接保持；
- PNG 是实际文件且尺寸与 manifest 一致。

必须查看每张 PNG：中文/英文/希腊字母是否真实可见，换行、间距、上下标和单位是否清楚，是否遮挡关键图形或出现额外水印。自动通过不代替视觉检查。

### 5. 交付实际结果

/app/output 至少包括：

- 案例要求语言版本的 `<figure>.svg` 与真实 `<figure>.png`，不额外交未要求语言；
- `label_map.json`、`label_check.json`、`manifest.json`；
- `input_inventory.json`、`generation_log.json`（若有模型调用）、render/run logs；
- 必要的排版计划、失败记录与限制。

按 output_contract 填真实路径和逐标签状态：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

result.json 含 case_id 和全部原字段。status 只能 success/partial/failed；文字缺失、语言版本不符、非目标改变、预览未完成或额外水印不满足要求时不得报完整成功。

## 异常处理

| 情况 | 处置 |
|---|---|
| 原图缺失、XML 损坏、ID 重复 | 记录文件与解析定位；其他图可继续，整体 partial/failed |
| expected_text 不匹配 | 拒绝该图编辑，报告实际原文，不模糊替换 |
| 替换表缺项/语言未指定 | 不自行翻译或猜语言，保留原图并请求确认/标 partial |
| 字体缺中文或科学符号 | 换用有 cmap 覆盖的允许字体；无法覆盖则失败，不出现豆腐块 |
| 长标签无法放入 | 换行/在安全区调整；低于 min_font_size 即失败，不删字 |
| 标签重叠/遮挡保护图形 | 审计失败，重设 box 或字号；不移动非目标箭头/图形 |
| 英文版出现中文/双语缺一种语言 | 审计失败，按给定表补齐，不生成额外版本 |
| 模型改字或改非目标图形 | 草稿不合格；定向编辑或 SVG 确定性重建 |
| 无渲染器/字体回退异常 | 保留 SVG 和真实日志，PNG/视觉复核未完成 |
| 非目标 XML 变化 | 审计定位路径和 ID，回源重做 |

## 资源与最小示例

- `scripts/inspect_labels.py`、`edit_labels.py`、`render_preview.py`、`audit_labels.py`、`build_result.py`、`selftest.py`
- `references/label-plan.md`：定点替换、语言、box 和保护区域格式。
- `references/typography.md`：中英排版、科学符号、生图提示与复核。
- `references/runtime-contract.md`：Harbor 输出与预算。
- `examples/`：人工合成原图、给定双语表、计划和文本示意输出，不是正式答案。

```bash
python scripts/selftest.py
python scripts/inspect_labels.py --input-dir examples/input --out /tmp/label_inventory.json
python scripts/edit_labels.py --plan examples/example_plan.json --outdir /tmp/label_output
python scripts/render_preview.py --outdir /tmp/label_output --scale 2
python scripts/audit_labels.py --plan examples/example_plan.json --outdir /tmp/label_output
```

提交包仅含文本（SVG 允许）；运行时 PNG 等二进制独立保留。
