---
name: academic-ppt-editor
description: 生成并迭代编辑可编辑学术 PPTX，适用于 academic presentation、论文汇报、组会/答辩、按真实模板成稿、修改起始 deck、局部改写、图表插入或数据绑定、多轮版本 diff/回退；提取研究问题—方法—结果—限制主线，保留逐页 PDF 证据、Figure/Table/数据引用和 Speaker/Transition/Q&A 备注，以 shape/占位符精确定位编辑，保护非目标页面与母版，输出原生 chart/workbook、真实 PDF/PNG 和版本记录。不用于段落机械分页、位图估读编造数据、整页截图冒充可编辑 PPT、无条件重建旧稿或提交正式案例答案。
---

# 学术 PPT 生成与编辑（页级证据 · 定点修改 · 数据图表 · 可回退迭代）

## 适用条件与交付

输入为实际论文/研究材料、任务书，以及 create 所需 template.pptx 或 edit/adapt 所需 starting_deck.pptx。受众、语言、时长、页数、模板、软件版本和编辑范围以 case.json/task.md 为准，不套用示例约束。

交付包括可编辑 presentation.pptx、逐页 evidence_map、原生 speaker notes、真实 slides.pdf/PNG、渲染与视觉检查、结构化 result.json。编辑任务还需 before/after 快照、change_log、逐页 version_diff 和可回退版本索引。

标题、正文、表格、图注和讲稿必须是原生对象。论文原图可引用；有准确数据时生成 PowerPoint 原生 chart + 内嵌 workbook。不得把整页截图或凭空曲线当作学术图表。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测 `/skills/weekly-skill`）。先读 environment/resources.yaml 和 requirements.txt，不假设软件状态。

### 0. 读取契约和实际材料

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
python $SKILL/scripts/make_deck_plan.py --case /input/case.json \
  --inventory /app/work/input_inventory.json --out /app/work/deck_plan_draft.json
```

记录 PDF 页数、真实 layout/占位符、模板尺寸、起始 deck 页数与 SHA256。明确本任务是整稿生成、单页生成、局部内容编辑、图表插入还是多轮迭代。已有 deck 需要局部修改时，不得重新生成整稿。make_deck_plan 生成脚手架（模式识别、真实 layout、模板主题字体、页数约束、每页骨架）；**脚手架不是答案**：按论文实际内容填写后使用。

若运行环境缺 python-pptx，先按任务许可尝试 `pip install python-pptx`（公开 PyPI，不含凭据）；仍不可得时交付计划、证据库与说明并标 partial，不静默换路径。

### 1. 建立论文主线与页级证据

使用实际 PDF text/render/OCR 工具读取原文，提取研究问题、本文贡献、方法、关键结果、条件和限制。按“问题 → 方法 → 关键证据 → 限制 → 结论”组织页序，每页一个 claim；不要按章节顺序复制摘要或正文。

每页 evidence 必填 source、PDF 物理页码、section、Figure/Table ref、kind、attribution 和逐字 quote。标题页也使用论文首页 metadata 证据。示意图不作为实验结果；他人工作标 prior_work；未报告项不补造。规则见 references/narrative-evidence.md。

图表数据只来自论文正文、数据表或任务提供的数据。位图不能可靠取数时保留原图，不视觉估读后生成“精确”曲线。误差线、多面板和复杂统计图超出原生重绘能力时引用原图并说明。

### 2. 编写生成或编辑计划

**整稿/单页生成：** 使用 references/deck-plan.md，可在 make_deck_plan 脚手架上修订。每页包含 id、kind、claim、title、body、真实 layout、elements、evidence、notes；设置 exact/min/max 页数和 strict_numbers。原生 chart 指定 categories、series、单位、轴标题和合理轴范围。项目符号经段落属性挂载，不在文本里写字面 "•"。create 会在 change_log 记录每框的 fit_estimate；正文估算超框时默认只记 overflow_risk，由你决定缩短、拆页或调整框体；若明确需要自动缩字号兜底，在 plan 的 style 中设 `auto_fit: true`（在 min_font_size 下限内缩放）。

**已有 deck 定点编辑：** 使用 references/editing-versioning.md。edit_plan 指定 base_plan、starting_deck 和 operations，按 slide + shape_name/shape_id/placeholder_idx 唯一定位：

- replace_runs：保留 run 格式，替换唯一预期文本；
- replace_shape_text：整体改写，混合格式可能重置；
- set_notes：更新 Speaker/Transition/Q&A；
- move_resize：先核对 expected_box；
- update_chart：先核对 expected_data，再更新内嵌 workbook；
- add/delete 原生对象；
- reorder_slides：最后执行，保留 slide_id。

expected_text、expected_box 或 expected_data 不匹配时拒绝操作，不模糊选择其他对象。不要为改一页而覆盖母版或后续页面。

### 3A. 生成可编辑初稿

```bash
python $SKILL/scripts/create_deck.py \
  --plan /app/work/deck_plan.json --outdir /app/work/v1
python $SKILL/scripts/version_deck.py snapshot \
  --pptx /app/work/v1/presentation.pptx --workdir /app/work/versions \
  --label initial --note "first complete source-mapped deck"
```

create 按真实 layout 名称/索引填占位符，保留母版/版式/theme，生成原生文本、表格、图片或 chart/workbook，并写 evidence_map、speaker_notes、manifest 和 change_log。

### 3B. 执行局部修订并验证非目标保持

```bash
python $SKILL/scripts/edit_deck.py --plan /app/work/edit_plan.json \
  --outdir /app/output --workdir /app/work
python $SKILL/scripts/verify_edit.py \
  --receipt /app/output/edit_receipt.json --outdir /app/output
python $SKILL/scripts/version_deck.py diff \
  --before /app/work/revisions/<revision_id>/before.pptx \
  --after /app/output/presentation.pptx --out /app/output/version_diff.json
```

edit_deck 自动保留带 revision_id 的 before/after PPTX 和 SHA256；edit_receipt 记录目标 slide/shape。verify_edit 比较非目标 shape XML、图片哈希、未触及页面及模板部件，发现意外变化即失败。

version_diff.json/.md 按 slide_id 报告页序、备注、shape 文本/几何、图片和图表数据变化。多轮修改必须能说明当前交付版及其来源。

需要回退时：

```bash
python $SKILL/scripts/version_deck.py rollback \
  --workdir /app/work/versions --version v001 \
  --out /app/work/rollback/presentation.pptx
```

回退先校验快照哈希，保留历史并写 rollback_log。回滚稿必须重新渲染和验证，不能自动成为 success。

### 4. 实际渲染当前交付版

```bash
python $SKILL/scripts/render_deck.py --outdir /app/output --dpi 110
```

LibreOffice headless 或 Windows PowerPoint COM 导出 PDF，pdftoppm/PyMuPDF 生成逐页 PNG。render_log 记录真实 renderer、文件、SHA256 和错误；不能用论文页面、旧版预览或合成截图替代当前 PPTX 渲染。

无渲染器时返回 3、manifest 标 partial；不得伪造预览成功。

### 5. 验证科学引用、编辑边界和文件结构

```bash
python $SKILL/scripts/verify_deck.py \
  --plan /app/output/deck_plan.json --outdir /app/output
```

verification.json 检查：

1. 页数、原生文字和每页 Speaker/Transition 备注；
2. 每页证据 quote 在指定 PDF 页逐字匹配；
3. 可见数字/单位、Figure/Table 编号与证据一致；
4. 结果页不能只有 schematic，证据归属明确；
5. 母版/版式/theme 未改变，shape 不出画布、不缩小到最低字号以下、不无声明重叠；
6. 原生 chart 具有可编辑内嵌 workbook，series 数值进入证据检查；
7. 没有整页栅格化冒充可编辑页面；
8. 当前 PDF 和每页有效 PNG 存在。

另有三类**建议性警告**（写入 verification.json 的 warnings，不阻断通过）：疑似模板占位提示文字残留、文本适配估算超框（1.25 倍以上重点处理）、图片放置宽高比与素材不一致；QA 渲染不可靠字体与安全清单外字体同样给警告。警告逐条确认：真实问题就修，确属正常内容则忽略。

`--skip-render` 只用于开发，不能作为最终通过。

内容回读：`python $SKILL/scripts/dump_deck.py /app/output/presentation.pptx` 用纯标准库逐页列出文本、表格、图片描述与备注，内联标记疑似占位残留，供快速比对计划与实际内容。

**逐页查看当前版 PNG，写 visual_review.json。** 重点检查局部修改后的换行、图表裁切/轴范围、字体替换、项目符号、页脚/Logo、图表编号及新旧版本差异。自动 XML/几何通过不证明科学语义或视觉效果。

### 6. 按契约交付结果与版本定位

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

result.json 含 case_id 和全部 output_contract 字段，给出当前 presentation、evidence_map、speaker_notes、render/visual 记录、sources、status、uncertainty、change_log、edit_receipt 和 version_diff 的真实路径。

只有可编辑 deck、证据/备注、编辑边界、真实渲染和视觉复核均完成才 success；部分完成标 partial 并列限制。缺论文/模板、目标不唯一、预期值不符、非目标被改或版本哈希异常时停止相关步骤，不静默降级检查。

## 最小合成示例

示例生成三页合成论文、真实模板和原图，初稿结果页使用 80/92 的原生数据图表；第二次定点修改第 2 页文字/备注和第 4 页图表位置，其他页面保持。

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/inspect_inputs.py --input-dir examples/work --out /tmp/inventory.json
python scripts/make_deck_plan.py --case examples/input/case.json --inventory /tmp/inventory.json --out /tmp/deck_plan_draft.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir examples/work/v1
python scripts/version_deck.py snapshot --pptx examples/work/v1/presentation.pptx \
  --workdir examples/work/versions --label initial
python scripts/edit_deck.py --plan examples/example_edit_plan.json \
  --outdir examples/work/v2 --workdir examples/work/history
python scripts/verify_edit.py --receipt examples/work/v2/edit_receipt.json --outdir examples/work/v2
python scripts/version_deck.py diff --before examples/work/v1/presentation.pptx \
  --after examples/work/v2/presentation.pptx --out examples/work/v2/version_diff.json
python scripts/render_deck.py --outdir examples/work/v2
python scripts/verify_deck.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
python scripts/dump_deck.py examples/work/v2/presentation.pptx
python scripts/selftest.py
```

expected_output 只保留真实运行的文本记录，不含 PPTX/PDF/PNG。无渲染器时可用 selftest `--skip-render` 做开发检查，不表示预览通过。

## 资源与参考

- scripts/create_deck.py、inspect_inputs.py、make_deck_plan.py：真实模板与原生对象生成、输入盘点与计划脚手架。
- scripts/edit_deck.py、verify_edit.py：受保护的局部编辑和非目标保持验证。
- scripts/version_deck.py：命名快照、逐页 diff 和哈希校验回退。
- scripts/office_render.py、render_deck.py、verify_deck.py、dump_deck.py：真实渲染、证据/结构验证与成品回读。
- scripts/deck_metrics.py、imgmeta.py：文本适配估算、字体安全与图像元数据（零第三方依赖）。
- references/：叙事证据、计划、编辑版本和 Harbor 异常处理。

公开参考：anthropics/skills pptx（MIT）的字体安全清单、占位残留检查、文本溢出纪律与逐页视觉 QA 清单；EasySlides 的原生 DrawingML/模板复用；ppt-master 的已有 deck 局部编辑和未触及页面保持原则：https://github.com/anthropics/skills/tree/main/skills/pptx ，https://github.com/Rimagination/easyslides/blob/main/SKILL.md ，https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/workflows/edit-native-pptx.md 。本作品使用 python-pptx 独立实现，未复制其二进制模板。
