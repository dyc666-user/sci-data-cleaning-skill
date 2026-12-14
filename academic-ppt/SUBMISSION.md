# 提交说明：paper-to-academic-ppt —— 主线重组与页级证据保持

## 好任务

论文转学术 PPT 的核心不是把段落切成 bullets，而是在固定受众、时长、页数和模板内重新组织研究问题、方法、关键结果与限制。实际失败常发生在图表编号错配、数值/单位搬运错误、示意图被当成实验结果、讲稿重复页面、起始 deck 被重建、母版/页脚被覆盖，以及导出后文字溢出或字体替换。

本 Skill 面向需要可讲、可核验、可继续编辑的论文汇报、journal club 和学术答辩。平台固定正式案例和对照由组织方提供，本提交不包含其答案。

## 好作品

入口 SKILL.md 规定“实际材料盘点 → 主线与页级 claim → 逐页证据/备注计划 → create/adapt → 真实渲染 → 自动与视觉复核 → 契约结果”。

关键实现：

1. `inspect_inputs.py` 记录 PDF/PPTX、真实 layout、占位符、起始 deck 和 SHA256，不假定 Office 默认模板。
2. `create_deck.py` 使用 python-pptx 保留真实母版/版式/theme。create 按实际 layout 新建；adapt 一页计划对应一页起始 deck，只修改声明对象。文字、表格和来源脚注为原生对象，论文图片保持宽高比，备注写入 PPTX notes。
3. 每页 evidence 包含 PDF 物理页码、section、Figure/Table ref、kind、own/prior_work 等 attribution 和逐字 quote。标题页也不能缺来源。
4. `verify_deck.py` 按页验证引文、可见数字/单位、图表编号、证据归属、备注与过渡、页数、模板 XML/关系、shape 边界、字号/重叠、整页栅格化和真实预览数量。
5. `office_render.py`/`render_deck.py` 通过 LibreOffice 或 PowerPoint 实际导出 PDF，再用 pdftoppm/PyMuPDF 生成 PNG，记录 renderer、哈希和失败原因。
6. 自动检查不能替代科学语义和视觉复核；Skill 要求逐页查看并写 visual_review.json，缺材料、字体替换、公式图片或无渲染器均如实降级。

公开参考为 EasySlides 的原生 DrawingML、模板复用和渲染检查思路；本作品以 python-pptx 独立实现，未依赖其二进制资源，链接见 references/runtime-contract.md。

## 好效果

不声称平台正式案例、对照增益或测评分数。真实完成的合成验证如下：

- **8 项集成/负例测试全部通过**，本机完整运行约 16 秒。
- 文本生成器实际创建三页合成论文、Figure 1 和真实模板；构建 6 页可编辑 PPTX，每页含原生 Speaker/Transition/Q&A 备注。
- 所有页级 quote 均在指定 PDF 页核验通过；结果页的 92%、80% 和 12 percentage points 有同页证据，Figure 1 编号一致。
- Microsoft PowerPoint COM 实际导出 slides.pdf，并生成 **6 张 1467×825 PNG**；自动验证 0 失败。
- 已逐页查看 6 张 PNG：标题、bullets、图注、图表和来源脚注可读，未见溢出、遮挡或模板破坏。
- 负例真实识别：错误逐字引文、缺失备注、页数不符合 exact、整页大图冒充可编辑页面。
- adapt 测试保留 6 页、Figure 1 和原母版/版式/theme，说明可从起始 deck 修改而非整份重建。

上述证据只证明合成接口与可靠性，不等同于正式科研内容质量或平台对照增益。
