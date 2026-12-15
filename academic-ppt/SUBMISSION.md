# 提交说明：paper-to-academic-ppt —— 主线重组与页级证据保持（v2）

## 好任务

论文转学术 PPT 的核心不是把段落切成 bullets，而是在固定受众、时长、页数和模板内重新组织研究问题、方法、关键结果与限制。实际失败常发生在图表编号错配、数值/单位搬运错误、示意图被当成实验结果、讲稿重复页面、起始 deck 被重建、母版/页脚被覆盖，以及导出后文字溢出或字体替换。

本 Skill 面向需要可讲、可核验、可继续编辑的论文汇报、journal club 和学术答辩。平台固定正式案例和对照由组织方提供，本提交不包含其答案。

## 好作品

入口 SKILL.md 规定“实际材料盘点 → 计划脚手架 → 主线与页级 claim → 逐页证据/备注计划 → create/adapt → 真实渲染 → 自动与视觉复核 → 契约结果”。

关键实现（v2 增量加粗）：

1. `inspect_inputs.py` 记录 PDF/PPTX、真实 layout、占位符、起始 deck 和 SHA256，不假定 Office 默认模板。
2. **`make_deck_plan.py` 从 case+盘点生成计划脚手架**：create/adapt 模式识别、真实 layout 名称、从 theme XML 提取的模板主题字体、页数约束（“exactly N 页/N–M 页”自动解析）、每页骨架；Agent 只填科学内容，不再手写机械字段。
3. `create_deck.py` 使用 python-pptx 保留真实母版/版式/theme。create 按实际 layout 新建；adapt 一页计划对应一页起始 deck。**项目符号经 buChar 段落属性挂载，不再在文本中写字面 "•"（避免与版式符号重复）；文本适配估算在 min_font_size 下限内自动缩字号并把 fit_estimate 写入 change_log；**文字、表格和来源脚注为原生对象，论文图片保持宽高比，备注写入 PPTX notes。
4. 每页 evidence 包含 PDF 物理页码、section、Figure/Table ref、kind、own/prior_work 等 attribution 和逐字 quote。标题页也不能缺来源。
5. `verify_deck.py` 按页验证引文、可见数字/单位、图表编号、证据归属、备注与过渡、页数、模板 XML/关系、shape 边界、字号/重叠、整页栅格化和真实预览数量；**新增模板提示文字残留检查（PLACEHOLDER_RESIDUE）、文本溢出估算（TEXT_OVERFLOW_RISK）、图片拉伸检查（IMAGE_STRETCHED）和字体安全警告**（安全清单/QA 不可靠清单，见 references/runtime-contract.md）。
6. **`dump_deck.py` 用纯标准库回读成品 PPTX**（逐页文本、表格、图片描述、备注），供内容 QA 与残留 grep，不依赖 python-pptx。
7. `office_render.py`/`render_deck.py` 通过 LibreOffice 或 PowerPoint 实际导出 PDF，再用 pdftoppm/PyMuPDF 生成 PNG，记录 renderer、哈希和失败原因。
8. 自动检查不能替代科学语义和视觉复核；Skill 要求逐页查看并写 visual_review.json，缺材料、字体替换、公式图片或无渲染器均如实降级。

公开参考为 anthropics/skills pptx（MIT）的字体安全清单、占位残留检查、文本溢出纪律和视觉 QA 清单，以及 EasySlides 的原生 DrawingML、模板复用和渲染检查思路；本作品以 python-pptx 独立实现，未复制其代码或二进制资源，链接见 references/runtime-contract.md。

## 好效果

不声称平台正式案例、对照增益或测评分数。真实完成的合成验证如下：

- **13 项集成/负例测试全部通过**（v1 的 8 项 + 新增 5 项），本机完整运行约 30 秒。
- **受限环境验证**：在只装 python-pptx、无 pypdf、无 matplotlib 的全新 venv 中，inspect → make_deck_plan → create → render → verify → dump 全链路通过（PDF 文本走系统 pdftotext，引文核验不受 pypdf 缺失影响）。
- 文本生成器实际创建三页合成论文、Figure 1 和真实模板；构建 6 页可编辑 PPTX，每页含原生 Speaker/Transition/Q&A 备注。
- 所有页级 quote 均在指定 PDF 页核验通过；结果页的 92%、80% 和 12 percentage points 有同页证据，Figure 1 编号一致。
- PowerPoint COM 实际导出 slides.pdf 与 6 张 PNG；自动验证 0 失败，并已逐页查看。
- 负例真实识别：错误逐字引文、缺失备注、页数不符合 exact、整页大图冒充可编辑页面、**模板提示文字残留、拉伸变形的图片、估算超高 1.25 倍的正文溢出**；**超长正文在 create 阶段被自动缩字号并留下 fit_adjusted 记录**。
- adapt 测试保留 6 页、Figure 1 和原母版/版式/theme，说明可从起始 deck 修改而非整份重建。
- 仍有限制：文本适配是经验估算（非排版引擎），1.05–1.25 倍区间只记警告；CJK 与未安装字体的实际换行仍以最终渲染复核为准；主题字体仅在模板 theme XML 声明时可提取。

上述证据只证明合成接口与可靠性，不等同于正式科研内容质量或平台对照增益。
