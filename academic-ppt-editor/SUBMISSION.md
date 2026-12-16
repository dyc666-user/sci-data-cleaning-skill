# 提交说明：academic-ppt-editor —— 证据保持的局部编辑与可回退迭代（v2）

## 好任务

学术 PPT 制作既包括从论文组织页面，也包括在已有稿上持续修改：压缩或换受众、插入论文图表、调整单页布局、更新备注和页序。高频失败不是“不能生成 PPT”，而是局部修改误伤母版或其他页面、图表数据与论文脱节、多轮后无法识别交付版或回退，以及导出后文字/图表裁切。

本作品针对可核验的生成—编辑链路：每页主张挂接原文证据，编辑按对象精确定位，修改前后可比较、可恢复，最终版本重新渲染。正式案例、白板和平台对照由组织方提供。

## 好作品

入口 SKILL.md 将整稿生成和已有 deck 局部编辑分流，禁止为改一页而无条件重建整稿。

1. `inspect_inputs.py` 盘点论文、真实模板、layout、占位符和起始 deck；**`make_deck_plan.py` 生成计划脚手架**：create/adapt 模式识别、真实 layout 名称、从 theme XML 提取的模板主题字体、页数约束自动解析。
2. `create_deck.py` 保留母版/版式/theme，生成原生文字、表格、图片、speaker notes；对正文/数据表中的准确值生成 PowerPoint 原生 chart 和内嵌 workbook。**项目符号经 buChar 段落属性挂载（不在文本中写字面 "•"）；文本适配估算写入 change_log（overflow_risk 提示），可选 style.auto_fit=true 在 min_font_size 下限内自动缩字号。**
3. `edit_deck.py` 按 slide + shape_name/shape_id/placeholder_idx 定点操作。expected_text、expected_box、expected_data 必须先匹配，支持 run 内替换、整体文本、备注、移动/缩放、增删对象、图表数据更新和页序调整。
4. 每次编辑自动保存 before/after PPTX、revision_id 和 SHA256。`verify_edit.py` 检查非目标 shape XML、图片哈希、未触及页面和模板部件；`version_deck.py` 输出逐页/逐对象 diff、命名版本索引和哈希校验回退。
5. `verify_deck.py` 继续检查逐页 PDF 引文、数字/单位、Figure/Table、备注、证据归属、页数、几何边界、整页栅格化、chart workbook 和真实预览数量；**新增模板提示文字残留、文本溢出估算、图片拉伸和字体安全四类建议性警告**（写入 warnings，不阻断通过，由 Agent 逐条确认后修复或忽略）。
6. **`dump_deck.py` 纯标准库回读成品 PPTX**（逐页文本、表格、图片描述、备注），供内容 QA 与残留 grep。
7. 当前交付版通过 LibreOffice/PowerPoint 导出 PDF 和 PNG，另写 visual_review；旧版预览不能替代当前版。

公开参考 anthropics/skills pptx（MIT）的字体安全清单、占位残留检查与文本溢出纪律，EasySlides 的原生 DrawingML/模板复用，以及 ppt-master 的局部编辑/未触及页面保持原则；实现使用 python-pptx 独立完成，链接见 SKILL.md 与 references/runtime-contract.md。

## 好效果

不声称正式案例、对照增益或平台成绩。实际合成验证如下：

- **16 项集成/负例测试全部通过**（v1 的 11 项 + 新增 5 项），本机完整运行约 40 秒。
- **受限环境验证**：在只装 python-pptx、无 pypdf、无 matplotlib 的全新 venv 中，inspect → make_deck_plan → create → edit → verify → render → dump 全链路通过（PDF 文本走系统 pdftotext）。
- 初稿为 6 页可编辑 PPTX，含原生 Speaker/Transition/Q&A；结果页为原生 chart，内嵌 workbook 数据 80/92，纵轴 0–100%。
- 所有页级 PDF 引文、数字和 Figure 1 引用通过；PowerPoint COM 实际导出 PDF 和 6 张 PNG。
- 第二轮执行 3 个局部操作后，**18 个非目标 shape、4 张未触及页面及模板保持不变**；逐页 diff 仅报告第 2、4 页。
- 错误 expected_text、expected_box 和 expected_data 均真实拒绝；update_chart 能更新内嵌数据。
- 命名快照 v001/v002、版本索引和回退实测通过，回退文件 SHA256 与初稿一致。
- 错误引文、缺备注、页数超限、整页栅格化负例均被识别；**模板提示文字残留与图片拉伸以警告提示且不阻断通过**；**超长正文默认仅记录 overflow_risk，显式开启 auto_fit 后才自动缩字号（两路行为均有测试锁定）**。
- 已逐页查看最终渲染，修正了原生图表默认截断纵轴造成的视觉夸大；最终 0–100% 图表、文字和来源脚注未见溢出或遮挡。
- 仍有限制：文本适配是经验估算（非排版引擎），1.05–1.25 倍区间只记警告；CJK 与未安装字体的实际换行以最终渲染复核为准。

这些结果证明合成工作流和版本可靠性，不等同于正式科研内容质量或平台对照提升。
