# academic-ppt-template-fit — 论文 → 模板化、可编辑、可复核的学术演示

把论文 PDF（或既有演示稿）套进**指定的真实 PPT 模板**：母版、版式、占位符、主题字体与主题色原样保留并可证明；每页带论文页码/图表编号定位与讲稿备注；论文原图按编号等比进入结果页；导出 PDF/PNG 并自动检查溢出、拉伸、残留、一致性，输出逐页偏差记录。适用于组会汇报、journal club、学术答辩、旧稿迁移到新模板。

## 快速开始

```bash
# 1) 盘点材料、提取论文文本与原图、生成计划脚手架
python scripts/run.py --input /input --work /app/work --output /app/output --stage prepare
# 2) 读 /app/work/paper_plain.md 与 figures.md，把 /app/work/deck_plan_draft.json 填成 /app/work/deck_plan.json
#    （每页：kind/layout/claim/title/body/evidence(逐字 quote)/notes；格式见 references/deck-plan.md）
# 3) 构建 + 渲染 + 验证 + 写 result.json
python scripts/run.py --input /input --work /app/work --output /app/output --stage finish
# 4) 看 preview/contact_sheet.png（或逐页 PNG），写 output/visual_review.json，再跑一次 --stage result
```

作为 Agent Skill 使用时，`SKILL.md` 是入口；人工或脚本调用时 `scripts/run.py` 是入口。无 python-pptx 的环境自动改用标准库 OOXML 构建器。

## 输入

| 文件 | 说明 |
|---|---|
| `case.json` | `case_id`、任务说明、`slide_count`（exact/min/max）、`output_contract`（字段名任意，`run.py --stage result` 会按语义映射并校验） |
| `task.md` | 受众、时长、语言、页数、版式要求 |
| 论文 `*.pdf` | 有文本层最佳；无文本层时记录并提示 OCR |
| `template.pptx` | 真实模板（create/migrate）；改稿任务给 `starting_deck.pptx`（adapt） |

## 输出（`/app/output`）

| 文件 | 内容 |
|---|---|
| `presentation.pptx` | 真实模板上的可编辑演示：原生文字/表格/图片/备注，母版与版式未改 |
| `slides.pdf`、`preview/slide-*.png`、`preview/contact_sheet.png` | 从 PPTX 真实导出 |
| `evidence_map.json`、`speaker_notes.md`、`deck_plan.json` | 页级证据、讲稿、复跑计划 |
| `template_check.json` | 母版/版式/theme 哈希对比、逐页版式与占位符使用 |
| `consistency_report.json`、`page_deviation.json`、`verification.json` | 批量一致性、逐页偏差、自动验证 |
| `issues.json`、`change_log.json`、`render_log.json`、`run_log.json` | 异常处置、修改记录、导出记录、运行记录 |
| `result.json` | `case_id` + `output_contract` 全部字段，`status`、`sources`、`uncertainty`、`limitations` |

## 参数

- `run.py`：`--stage prepare|finish|all|inspect|extract|scaffold|build|render|verify|result`、`--plan`、`--mode auto|create|adapt|migrate`、`--slides N`、`--dpi`（原图裁切，默认 220）、`--preview-dpi`（默认 110）、`--skip-render`。
- `extract_figures.py`：`--pdf --out-dir [--dpi] [--pages 1-12] [--backend auto|poppler|pymupdf]`。
- 计划 `style`：`title_font_size/body_font_size/caption_font_size/min_font_size`、`font_family`/`font_family_ea`、`accent_color/title_color/body_color/source_color`、`add_slide_numbers`。默认阶梯由模板画布与标题占位符高度决定（见 `references/style-rules.md`）。

## 环境

- 必需：Python ≥ 3.8 标准库；poppler `pdftotext`、`pdftoppm`。
- 可选（缺失时自动降级并记录）：python-pptx（否则 OOXML 构建器）、PyMuPDF（否则 poppler）、Pillow（否则不做像素去白边与拼图）、LibreOffice 或 PowerPoint（否则无预览，状态 partial）、pypdf（否则无 poppler 时无法取文本）。
- 字体：优先模板主题字体；未安装时替换为已安装字体并记录。

## 自检

```bash
python scripts/selftest.py              # 12 项正负例，约 35 秒（含一次 PowerPoint/LibreOffice 导出）
python scripts/selftest.py --skip-render
```

## 限制

- 文本溢出与标题换行是经验估算，最终以导出 PNG 的逐页视觉复核为准。
- 原图提取按"图注在图下方"的版式启发式，单栏期刊、图注在上方或纯文字图可能给出低置信裁切。
- adapt 模式保留原作者的标题/正文格式，不用计划字体覆盖。
- 平台固定案例的对照结果由组织方提供；作者侧对照见 `docs/COMPARISON.md`。

## 维护

`scripts/pptx_profile.py`（模板适配层）与 `scripts/verify_deck.py` 可单独用于任意 PPTX 的画像与检查。新增检查项时在 `verify_deck.py` 中以 `fail(code, ...)` / `warnings.append(...)` 记录，并同步更新 `references/exceptions.md`。

公开方法参考：anthropics/skills 的 pptx Skill（MIT）与 python-pptx 文档；本作品独立实现。
