---
name: academic-ppt-template
description: 将论文和既有学术 PPT 适配到指定真实模板，适用于 template application、母版/版式继承、placeholder 映射、换模板、批量统一字体颜色页脚、长标题与文本溢出、多图容器和论文汇报；提取研究问题—方法—结果—限制主线，保留逐页 PDF 证据和讲稿，按语义角色选择 layout，使用真实字体测量和最小字号阶梯，核验主题色/对比度/图表比例/整册一致性并导出 PDF/PNG。不用于默认模板冒充指定母版、无限缩字、未声明裁图、只修前几页或提交正式案例答案。
---

# 学术 PPT 模板与格式适配（真实继承 · 槽位映射 · 字体测量 · 整册一致）

## 适用条件与完成标准

输入为实际论文/材料、任务书和指定 template.pptx；edit/adapt 任务另给 starting_deck.pptx。受众、语言、时长、页数、模板和软件版本以 case.json/task.md 为准。

交付当前版可编辑 presentation.pptx、逐页 evidence_map、原生 notes、真实 PDF/PNG、template_profile/template_check、verification、visual_review 和 result.json。编辑任务另保留 before/after、edit_verification 和 version_diff。

指定模板必须真实发生继承：每页可追溯到目标 layout part，声明内容位于正确 placeholder，master/layout/theme 未被覆盖。不能仅模仿封面颜色、只修前几页或把普通悬浮文本框称为模板套用。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测 `/skills/weekly-skill`）。先读 environment/resources.yaml、requirements.txt 和实际输出契约。

### 0. 盘点论文、模板和起始 deck

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
python $SKILL/scripts/profile_template.py --template /input/template.pptx \
  --out /app/work/template_profile.json
```

template_profile 记录模板 SHA256、画布、master/layout part、placeholder idx/type/几何、role candidates、主题色和 major/minor 中英文字体。已有 deck 还检查各页 layout 使用，防止残留旧模板。

模板损坏、缺指定 layout 或占位符关系不可读时明确失败，不擅自换默认模板。

### 1. 提取论文主线和页级证据

用实际 PDF text/render/OCR 工具提取研究问题、方法、关键结果、限制和 Figure/Table/数据定位。按“问题 → 方法 → 关键证据 → 限制 → 结论”组织页序，每页一个 claim，不按段落机械分页。

每页 evidence 包含 source、PDF 物理页码、section、Figure/Table ref、kind、attribution 和逐字 quote。标题页也需 metadata 来源。示意图不冒充实测结果，位图估读不冒充准确数据。详见 references/narrative-evidence.md。

### 2. 建立语义角色、槽位与格式计划

按 template_profile 将页面语义映射到真实 layout：

```json
"layout_map": {
  "title": "Academic Title",
  "content": "Academic Content",
  "two_content": "Academic Two Content"
}
```

每页写 layout_role，而不是假定固定索引。标题和正文优先填 title/body/OBJECT placeholder；额外 text/image/table/chart 用 placeholder_idx 进入指定槽位。槽位不足时才在版心内添加原生对象，并记录原因，不能覆盖页脚/Logo。

格式计划明确：

- title/body 字号及 min_title/min_body；
- font_family 或实际 font_file、中英文回退要求；
- title/body 颜色、背景和对比度；
- 图片 contain 或显式 `fit:"crop"`；
- 原生 chart 的容器、数据、单位和轴范围；
- SourceNote/页脚/页码及同 layout 标题的一致性例外。

完整格式见 references/deck-plan.md 和 references/template-adaptation.md。

### 3. 生成或局部修改当前版本

```bash
python $SKILL/scripts/create_deck.py --plan /app/work/deck_plan.json --outdir /app/work/v1
```

create_deck 按 layout_role 解析实际版式。OBJECT placeholder 若没有高级 insert 方法，会在其几何内创建原生对象、复制 `p:ph` 继承关系并移除空占位符；后续审计必须确认，不能假定成功。

auto_fit 使用实际字体文件和 Pillow 测量文本行数/高度，每次下降 0.5pt，保持相对层级。达到最小字号仍放不下即失败；优先重写页级主张或换 layout，不无限缩字。

已有 deck 的修订继续使用定点编辑，不因换一页内容重建整稿：

```bash
python $SKILL/scripts/edit_deck.py --plan /app/work/edit_plan.json \
  --outdir /app/output --workdir /app/work
python $SKILL/scripts/verify_edit.py --receipt /app/output/edit_receipt.json --outdir /app/output
python $SKILL/scripts/version_deck.py diff \
  --before /app/work/revisions/<revision_id>/before.pptx \
  --after /app/output/presentation.pptx --out /app/output/version_diff.json
```

### 4. 验证模板继承与批量格式

```bash
python $SKILL/scripts/verify_template.py \
  --plan /app/output/deck_plan.json --outdir /app/output
```

template_check.json 检查：

1. master/layout/theme XML 与关系未改变；
2. 每页 layout_role 对应实际 layout name/part；
3. 声明的 placeholder idx、对象名称和 is_placeholder 继承有效；
4. 所有文字以真实字体测量，不低于标题/正文最小字号；
5. 标题/正文与声明背景达到 3.0/4.5 对比度阈值；
6. 图片无拉伸，crop 必须显式声明；
7. 同一 layout 标题几何一致，SourceNote 跨页位置/尺寸一致。

复杂背景、图表内部文字和裁切是否合理仍需视觉复核。自动检查不能证明所有模板的科学表达和美观。

### 5. 渲染当前版并验证论文证据

```bash
python $SKILL/scripts/render_deck.py --outdir /app/output --dpi 110
python $SKILL/scripts/verify_deck.py \
  --plan /app/output/deck_plan.json --outdir /app/output
```

使用 LibreOffice 或 PowerPoint 实际导出当前 PPTX，再生成逐页 PNG。verify_deck 另检查页数、原生 notes、逐字引文、数字/单位、Figure/Table、证据归属、chart workbook、边界/重叠、整页栅格化和预览数量。

逐页查看 PNG 并写 visual_review.json：标题换行、字体替换、项目符号、图表坐标轴/图例、crop、页脚/Logo、旧模板残留和跨页一致性。旧版本预览不能代替当前版。无渲染器时标 partial，不伪造成功。

### 6. 按契约返回真实结果

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

result.json 含 case_id 和全部 output_contract 字段，给出 presentation、evidence、notes、template_profile/check、render/visual、source、change/version 记录的真实路径与状态。

只有可编辑 deck、证据/备注、模板继承、整册格式、真实渲染和视觉复核均完成才 success。缺字体、模板槽位不符、文本在最低字号仍溢出、图片变形、部分页残留旧模板或预览失败时标 partial/failed 并定位页面。

## 最小合成示例

文本生成器创建三页合成论文、真实模板和非默认 theme；模板 layout 重命名为 Academic Title/Content/Two Content。封面副标题和结果原生 chart 使用真实 placeholder。

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/profile_template.py --template examples/work/template.pptx --out examples/work/template_profile.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir examples/work/v1
python scripts/edit_deck.py --plan examples/example_edit_plan.json --outdir examples/work/v2 --workdir examples/work/history
python scripts/verify_edit.py --receipt examples/work/v2/edit_receipt.json --outdir examples/work/v2
python scripts/version_deck.py diff --before examples/work/v1/presentation.pptx --after examples/work/v2/presentation.pptx --out examples/work/v2/version_diff.json
python scripts/render_deck.py --outdir examples/work/v2
python scripts/verify_deck.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
python scripts/verify_template.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
python scripts/selftest.py
```

expected_output 只保留真实运行的文本记录，不含模板、PPTX、PDF、PNG 或快照。selftest `--skip-render` 仅供开发，不表示渲染通过。

## 资源与公开参考

- profile_template.py：母版、layout、placeholder、theme 字体/颜色画像。
- text_layout.py：实际字体测量与有下限的文本适配。
- verify_template.py：layout/slot 继承、对比度、图片和整册一致性。
- create_deck.py、edit_deck.py、version_deck.py：生成、局部编辑和版本回退。
- render_deck.py、verify_deck.py：真实预览和论文证据核验。

参考 pptx-from-layouts-skill 的模板画像/语义 layout 映射、EasySlides 的原生 DrawingML，以及 ppt-master 的未触及页面保持原则：https://github.com/tristan-mcinnis/pptx-from-layouts-skill ，https://github.com/Rimagination/easyslides/blob/main/SKILL.md ，https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/workflows/edit-native-pptx.md 。代码使用 python-pptx 独立实现，未复制其二进制模板。
