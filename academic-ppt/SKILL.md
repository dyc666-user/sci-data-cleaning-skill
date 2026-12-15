---
name: paper-to-academic-ppt
description: 将科研 PDF/研究材料重组为可编辑学术 PPTX，适用于 paper to slides、论文汇报、journal club、学术答辩、按指定模板或起始 deck 改稿；提取研究问题—方法—关键证据—限制主线，按受众/时长/页数设计页级主张，保留逐页 PDF 页码、章节、Figure/Table 与逐字引文映射，写入不重复页面的讲稿/过渡/问答备注，保持真实母版版式并导出 PDF/PNG 复核。不用于段落机械分页、编造论文结论、整页截图冒充可编辑 PPT 或提交预制的正式案例答案。
---

# 论文转学术 PPT（主线重组 · 页级证据 · 真实模板 · 可编辑交付）

## 适用条件

输入包含论文/研究材料、任务书，以及 create 所需真实 template.pptx 或 adapt 所需 starting_deck.pptx。以实际案例指定的受众、时长、语言、页数、模板和软件版本为准，不套用示例的 6 页或合成内容。

输出必须能继续编辑：标题、正文、表格、图注和备注为原生对象；论文原图可以嵌入，但不得把整页 PDF/PPT 截图当作可编辑演示。公式图片等例外要明确限制。

## Harbor 调用流程

`$SKILL` 是安装根目录（评测 `/skills/weekly-skill`）。依赖见 requirements.txt；先读 environment/resources.yaml，不假设安装路径或软件状态。

### 0. 读取契约并盘点实际材料

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
python $SKILL/scripts/inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
python $SKILL/scripts/make_deck_plan.py --case /input/case.json \
  --inventory /app/work/input_inventory.json --out /app/work/deck_plan_draft.json
```

读取 case.json、task.md、全部 PDF/PPTX。记录论文页数、模板尺寸、真实 layout 名称/索引、占位符、起始 deck 页数与源 SHA256。区分 create 和 adapt：任务要求修改起始 deck 时不能另起空白演示。make_deck_plan 生成脚手架（模式识别、真实 layout 名称、模板主题字体、页数约束、每页骨架），**脚手架不是答案**：按论文实际内容填写 claim、正文、元素与逐字证据后使用。

若运行环境缺 python-pptx，先按任务许可尝试 `pip install python-pptx`（公开 PyPI，不含凭据）；仍不可得时交付计划、证据库与说明并标 partial，不静默换路径。

### 1. 从论文建立主线和证据库

使用 environment 的 PDF text/render/OCR 工具读取实际论文。提取：

- 研究问题、本文贡献与相对已有工作的边界；
- 方法、数据、实验条件和评价指标；
- 支撑核心结论的 Figure/Table/公式/原文句；
- 作者限制、未报告项和结论适用范围。

先形成“问题 → 方法 → 关键证据 → 限制 → 结论”的页序，再按页数上限取舍。每页一个 claim，标题表达主张；不要按章节顺序粘贴摘要或正文。示意图不能冒充实测结果，他人工作标 prior_work。

每条页级证据保存 source、PDF 物理页码、section、Figure/Table ref、kind、attribution 和逐字 quote。quote 用于定位核验，页面 claim 可以凝练但不能增强因果、显著性或外推。详见 references/narrative-evidence.md。

### 2. 编写页级 deck_plan.json

格式见 references/deck-plan.md。可在 make_deck_plan 脚手架上修订。每页填写：

- id、kind、claim、title、body；
- create 的实际 layout，或 adapt 的同序号现有页；
- 原生文本/论文图片/表格 elements，坐标单位为英寸；
- evidence 列表，所有页面包括标题页都要有定位；
- notes.speaker、notes.transition、notes.qa，不复述页面文字；
- exact/min/max 页数、字体与 min_font_size、strict_numbers。

create 从真实 template 加页并保留母版/版式/theme；adapt 必须一页计划对应一页起始 deck，只更新声明的标题、正文、元素和备注，其他 shape 不动。布局不足时在内容区添加原生对象，不能覆盖页脚/Logo 或删除模板约束。

尽早写入 /app/work/deck_plan.json 和证据表，先形成可打开的部分版本，再完善。

### 3. 生成可编辑 PPTX、备注与证据映射

```bash
python $SKILL/scripts/create_deck.py \
  --plan /app/work/deck_plan.json --outdir /app/output
```

实际生成：

- presentation.pptx；
- deck_plan.json（解析后的复跑计划）；
- evidence_map.json、speaker_notes.md；
- deck_manifest.json、change_log.json、run_log.json。

构建器按真实 layout 名称/索引选择版式，填占位符或添加 DrawingML 文本/表格，图片保持宽高比，并写入 PPTX 原生 speaker notes。页数、起始 deck 对应关系或文件路径不满足时退出非零，不静默换模板。

### 4. 从交付 PPTX 实际渲染

```bash
python $SKILL/scripts/render_deck.py --outdir /app/output --dpi 110
```

优先 LibreOffice headless，Windows 可回退 PowerPoint COM；PDF 用 pdftoppm 或 PyMuPDF 转 PNG。生成 slides.pdf、preview/slide-*.png 和真实 render_log.json，并更新 manifest 的 renderer、路径、SHA256 与数量。

没有渲染器时返回 3 并标 preview unavailable；不能用合成截图或论文页面冒充 PPT 预览。

### 5. 验证证据、模板、备注、结构与预览

```bash
python $SKILL/scripts/verify_deck.py \
  --plan /app/output/deck_plan.json --outdir /app/output
```

verification.json 检查：

1. 实际页数与 exact/min/max 及计划一致；
2. 原模板/起始 deck 的母版、版式、theme XML 及关系未改变（新增 notes theme 允许）；
3. 每页有原生文字、非空 Speaker/Transition 备注，且不是页面复写；
4. 每条 quote 在指定 PDF 页/文本源中逐字匹配（忽略排版空白和断行连字符）；
5. 页面数字/单位能在本页证据中找到，Figure/Table 编号与 evidence.ref 一致；
6. 结果页不能只有 schematic，所有证据声明 own/prior_work/supplement/metadata；
7. shape 不出画布、不低于 min_font_size、不发生未声明重叠，不用整页大图冒充编辑性；
8. 模板占位提示文字零残留（"Click to add…"/"单击此处…"等模式直接失败）；
9. 文本适配估算：估算行高超框 1.25 倍即失败，1.05–1.25 记警告；图片放置宽高比与素材不一致即失败；
10. 字体安全：QA 渲染不可靠字体（Georgia、Impact、Calibri Light、Aptos 等）与安全列表外字体给出警告；
11. PDF 存在且每页一张有效 PNG。

`--skip-render` 只用于开发期结构检查，不能作为最终验证。

内容回读：`python $SKILL/scripts/dump_deck.py /app/output/presentation.pptx` 用纯标准库逐页列出文本、表格、图片描述与备注，供快速比对计划与实际内容，并内联标记疑似占位残留。

**逐页查看 PNG。** 自动几何检查不能发现所有文字溢出、字体替换或科学误读。检查标题换行、正文/图注字号、图中文字、项目符号、模板页脚、图表编号和主张一致性，将每页结果与未解决项写 `/app/output/visual_review.json`。未查看时标 pending，不声称完整通过。

### 6. 按 output_contract 返回真实结果

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

result.json 必须含 case_id 和全部原契约字段，给出 presentation、evidence_map、speaker_notes、PDF/PNG manifest、sources、status、uncertainty 和 change_log 的真实路径。字段名按实际 contract，不照搬示例。

status：只有可编辑 deck、证据/备注、渲染和视觉复核均完成才 success；部分完成标 partial 并列缺失项；论文/模板不可读或无有效产物标 failed。不要用自动脚本 pass 代替科学语义审查。

## 最小合成示例与自检

examples 不含正式案例或预置 PPTX/PDF。文本生成器创建三页合成论文、Figure 1 和真实模板：

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/inspect_inputs.py --input-dir examples/work --out /tmp/inventory.json
python scripts/make_deck_plan.py --case examples/input/case.json --inventory /tmp/inventory.json --out /tmp/deck_plan_draft.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir /tmp/paper_deck_output
python scripts/render_deck.py --outdir /tmp/paper_deck_output
python scripts/verify_deck.py --plan /tmp/paper_deck_output/deck_plan.json --outdir /tmp/paper_deck_output
python scripts/dump_deck.py /tmp/paper_deck_output/presentation.pptx
python scripts/selftest.py
```

expected_output 仅保留真实运行的文本/JSON/Markdown 记录；二进制由上述命令独立重建。无 Office 渲染器的开发机可用 `python scripts/selftest.py --skip-render`，但不能据此声称预览通过。

## 资源

- scripts/inspect_inputs.py：PDF/PPTX、layout 和占位符只读画像。
- scripts/make_deck_plan.py：case+盘点生成计划脚手架（模式、真实 layout、主题字体、页数约束）。
- scripts/create_deck.py：create/adapt、原生对象、项目符号属性、文本适配自动缩字号、备注和证据输出。
- scripts/office_render.py、render_deck.py：真实 Office/PDF/PNG 渲染。
- scripts/verify_deck.py：页级证据、模板保持、备注、结构、占位残留、文本适配、图片拉伸和字体安全验证。
- scripts/dump_deck.py：成品回读（纯标准库）。
- scripts/deck_metrics.py、imgmeta.py：文本适配估算、字体安全与图像元数据（零第三方依赖）。
- scripts/build_result.py：原 output_contract 字段构建。
- scripts/selftest.py：13 项合成正负例。
- references/：叙事证据、计划格式、运行时契约与异常处理。

公开参考：anthropics/skills pptx（MIT）的字体安全清单、占位残留检查、文本溢出纪律与逐页视觉 QA 清单；EasySlides 的原生 DrawingML、模板复用和渲染检查原则（见 references/runtime-contract.md）。本作品用 python-pptx 独立实现，不依赖其完整项目或二进制模板。
