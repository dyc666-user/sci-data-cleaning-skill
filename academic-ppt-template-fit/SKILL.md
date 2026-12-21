---
name: academic-ppt-template-fit
description: 把论文 PDF/研究材料或既有演示稿套进指定的真实 PPT 模板（母版、版式、占位符、主题字体与主题色保持可查），产出可编辑 PPTX、真实导出的 PDF/PNG、逐页证据映射、讲稿备注、模板继承与批量一致性检查记录。适用于 paper to slides、论文汇报、journal club、学术答辩、按模板生成演示、把旧 deck 迁移/适配到新模板、版式与字体颜色适配、图表等比适配。不用于整页截图冒充可编辑 PPT、预制答案或跳过模板直接用默认主题。
---

# 学术 PPT 模板与格式适配（模板真实继承 · 页级证据 · 可复核导出）

输入：`/input/case.json`、`/input/task.md`、论文 PDF（或文本材料）、模板 `template.pptx`，改稿任务另有起始 deck。
输出（`/app/output`）：`presentation.pptx`（真实模板/母版/版式，原生文字、表格、图片、备注）、`slides.pdf` + `preview/slide-*.png`、`evidence_map.json`、`speaker_notes.md`、`template_check.json`、`consistency_report.json`、`page_deviation.json`、`verification.json`、`change_log.json`、`render_log.json`、`result.json`。

`$SKILL` 是本 Skill 安装目录（评测环境 `/skills/weekly-skill`）。脚本只依赖 Python 标准库与 poppler（`pdftotext`/`pdftoppm`）；有 python-pptx 时用它构建，没有时自动改用内置 OOXML 构建器，结果文件相同。若评测环境提供 `environment/resources.yaml` 则先读它；`run.py --stage inspect` 会把实际可用的工具与字体写进 `input_inventory.json`，以实际结果为准。

## 流程（6 步，约 8–14 次模型请求）

### 1. 读契约与任务书

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
cat /input/task.md
```

记下 output_contract 字段、受众、时长、语言、页数（exact/min/max）、指定版式名、模板与起始 deck 文件名。实际案例约束优先于本文件的一切默认值。

### 2. 盘点材料、提取论文文本与原图、生成计划脚手架（1 条命令）

```bash
python $SKILL/scripts/run.py --input /input --work /app/work --output /app/output --stage prepare
```

得到 `/app/work/input_inventory.json`（模板版式/占位符/主题字体/主题色、字体环境、页数）、`/app/work/paper_plain.md`（逐页全文，按阅读顺序分栏不交错；另存 JSON 于 `/app/work/figures/<paper>/paper_text.json`）、`/app/work/figures.md`（原图裁切的编号、页码、置信度与 `/app/work/figures/<paper>/fig_p*_*.png` 路径）、`/app/work/deck_plan_draft.json`（模式 create/adapt/migrate、按角色选好的真实版式、字号阶梯、图文分栏与图注预置）。读 `deck_plan_draft.json` 的 `notes` 与 `style`，确认模式与版式；任务书指定版式时把对应页的 `layout` 改成该版式名。

### 3. 读论文，形成主线

按页读 `paper_plain.md`（先摘要、图注、结论，再方法与结果段），整理：研究问题 → 方法 → 关键结果（含 Figure/Table 编号与数值）→ 限制 → 结论。每页只放一个主张，标题即主张；不按章节顺序粘贴段落。

### 4. 写 `/app/work/deck_plan.json`（保存 early，可分两次写）

复制脚手架为 `deck_plan.json` 后逐页填写（格式见 `references/deck-plan.md`）：

- `kind`（title/outline/background/method/results/discussion/conclusion）、`layout`（盘点中的真实版式名）、`claim`、`title`（一行：中文 ≤ 20 字或英文 ≤ 45 字符；标题换行会压到模板装饰区）；
- `body`：≤ 5 条、每条 ≤ 2 行的可编辑要点；`body_box` 已为图文页预留左栏，不要删除；双栏版式用 `body_right` 填右栏；
- `elements`：脚手架已放入论文原图 + 图注（`FigureCaption`，编号与原图一致）；需要表格时用原生 `table`；
- `evidence`：每页 ≥ 1 条，含 `source`（PDF 路径）、物理页码 `page`、`section`、`ref`（Figure/Table 编号，无则省略）、`kind`、`attribution`（own/prior_work/supplement/metadata）和逐字 `quote`（从 `paper_plain.md` 原样复制同一行内的连续片段）。页面上的每个数字、图号都必须出现在本页 quote 中；
- `notes`：`speaker`（讲什么、为什么重要）、`transition`（如何引出下一页）、`qa`（预期问题与回答），不复述页面文字。

先写满前 3 页就运行 `python $SKILL/scripts/run.py ... --stage build` 保存可打开的早期版本，再补全其余页。

### 5. 构建、渲染、验证、写结果（1 条命令）

```bash
python $SKILL/scripts/run.py --input /input --work /app/work --output /app/output --stage finish
```

依次：`create_deck.py`（在真实模板上建页或原位改起始 deck，图片等比 contain、不拉伸；文本溢出时在 `min_font_size` 内缩字号并记录；缺图/缺版式/缺占位符按 `references/exceptions.md` 处置并写 `issues.json`）→ `render_deck.py`（LibreOffice 或 PowerPoint 导出 PDF，再转 PNG）→ `verify_deck.py`（页数、母版/版式/theme 字节级未改、逐条 quote 在指定页逐字匹配、数字与图号有来源、备注非空且不重复、占位提示零残留、字号下限、溢出估算、图片拉伸、标题位置/字号阶梯/页脚/页码一致性、逐页偏差）→ `build_result.py`（按 output_contract 写 `result.json`）。

`verification.json` 的 failures 必须清零；`page_deviation.json` 中 `deviated` 页逐一回源修正，不降低检查阈值。

### 6. 逐页视觉复核

先看 `preview/contact_sheet.png`（全部页面拼图，Pillow 缺失时逐张读 `preview/slide-*.png`）：标题换行、正文/图注字号、图中文字可读性、页脚与 Logo 未被遮挡、图号与主张一致、字体未被替换成缺字。写 `/app/output/visual_review.json`：

```json
{"status": "done", "reviewed_pages": 6, "per_page": [{"slide": 1, "ok": true, "notes": ""}], "unresolved": []}
```

发现问题 → 改 `deck_plan.json` → 重跑步骤 5 → 复看改动页。没有渲染器时 `render_log.json` 记录原因，`visual_review.json` 写 `"status": "pending"`，不得声称预览通过。

最后重跑 `--stage result`（或 `--stage finish`）刷新 `result.json`：全部完成才 `success`；否则 `partial` 并列出缺失项；论文/模板不可读且无有效产物才 `failed`。

## 三种模式（脚手架的 `existing`/`free_box` 字段仅供阅读，构建时忽略）

| 模式 | 触发 | 行为 |
|---|---|---|
| create | 只有模板 | 删除模板示例页，按版式新建；母版/版式/theme 原样保留 |
| adapt | 只有起始 deck（或任务要求改稿） | 一页计划对应一页现有页，只改声明的 title/body/notes/evidence 与新增元素，其他 shape 不动。封面页把 `kind` 设为 `title`，`body` 会写入副标题占位符；新增图片/表格放在 `free_box` 时正文占位符自动收窄到其左侧（记录 BODY_BOX_AUTO）；默认不加页码域 |
| migrate | 起始 deck + 新模板 | 内容来自起始 deck，页面在新模板上新建，`content_source` 记录来源页 |

## 预算与异常

64 次模型请求 / 900 秒 / 每次响应 16k tokens。步骤 2 与 5 各约 20–60 秒；读论文 2–3 次请求；写计划 1–2 次；看图 1–3 次（用拼图）；预计 8–14 次请求。先交付可打开的早期版本再完善。缺 python-pptx、缺渲染器、无文本层、模板缺版式/占位符、字体未安装、图源缺失、页数不符的识别与处置见 `references/exceptions.md`；所有处置写入 `issues.json` 与 `result.limitations`，不静默替换。

## 自检（合成示例，约 1 分钟）

```bash
python $SKILL/examples/make_example_assets.py --outdir /tmp/ex      # 合成论文 + 真实模板（含缺占位符版式）
python $SKILL/scripts/run.py --input $SKILL/examples/input --work /tmp/ex/work --output /tmp/ex/out --stage prepare
python $SKILL/scripts/create_deck.py --plan $SKILL/examples/example_plan.json --outdir /tmp/ex/out   # 示例计划，非案例答案
python $SKILL/scripts/run.py --input $SKILL/examples/input --work /tmp/ex/work --output /tmp/ex/out --stage render
python $SKILL/scripts/verify_deck.py --plan /tmp/ex/out/deck_plan.json --outdir /tmp/ex/out
python $SKILL/scripts/selftest.py                                        # 正负例回归
```

无 Office 渲染器时加 `--skip-render` 只做结构检查，不能据此声称预览通过。

## 资源

- `scripts/run.py`：一键编排（inspect/extract/scaffold/build/render/verify/result），记录各阶段耗时。
- `scripts/inspect_inputs.py`、`pptx_profile.py`：模板适配层——版式角色、占位符几何、主题字体/颜色、字体环境、母版/版式/theme 哈希（纯标准库，可复用于任意 PPTX）。
- `scripts/extract_figures.py`：论文逐页文本 + 原图裁切（图注定位、栏宽判断、像素去白边）。
- `scripts/make_deck_plan.py`：计划脚手架（模式、版式、字号阶梯、图文分栏、图注、页数约束）。
- `scripts/create_deck.py` / `ooxml_build.py`：python-pptx 构建器与标准库 OOXML 构建器（同一计划、同一产物）。
- `scripts/render_deck.py`、`office_render.py`：真实导出与 PNG；`dump_deck.py`：成品回读。
- `scripts/verify_deck.py`：证据、模板、备注、几何、一致性、偏差；`deck_metrics.py`、`imgmeta.py`：文本适配估算与图像元数据。
- `scripts/compare_runs.py`、`baseline_deck.py`：客观指标对照（基础做法 vs 本 Skill）。
- `references/`：deck-plan（计划格式）、narrative-evidence（主线与证据）、style-rules（字号阶梯、模板准备规范、导出设置、字体）、exceptions（异常矩阵）、runtime-contract（运行时与输出）。

公开方法参考：anthropics/skills 的 pptx Skill（MIT）的字体安全清单、占位提示残留检查与逐页视觉 QA；python-pptx 文档的占位符继承语义。本作品独立实现，未复制其代码或二进制资源。
