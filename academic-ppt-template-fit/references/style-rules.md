# 版式与字体规则：字号阶梯、模板准备、导出设置

## 1. 字号与间距阶梯（可解释的默认值，计划 `style` 可改）

| 角色 | 16:9 / 高 ≥ 7in | 4:3 / 小画布 | 说明 |
|---|---|---|---|
| 标题 | 30pt | 24pt | 标题即主张，≤ 2 行；标题不自动缩字号 |
| 章节页标题 | 26pt | 22pt | 用版式 section 角色 |
| 正文 | 18pt | 16pt | ≤ 5 条，每条 ≤ 2 行；自动缩字号下限 12pt（小画布 11pt） |
| 图注 | 12pt | 11pt | 斜体，来源色；编号与论文一致 |
| 来源注释 | 9pt | 9pt | 页脚，`SourceNote` |

间距：正文段后 8pt、行距 1.1；图文分栏左栏 45%、右栏 55%、间距 0.25in；页边距 0.5in；页脚区高 0.75in 保留给模板页脚/页码/Logo。正文字号层级 ≤ 3 级（`consistency_report.font_ladder`）。

## 2. 模板适配规则

1. **版式角色由占位符签名决定**：title（ctrTitle + subtitle）、section（仅 title）、content（title + body）、two_content（title + 2 body）、figure（含 pic 占位符或名称含 Picture/Caption）、blank（无占位符）。名称含 Section/Divider 优先归 section。
2. **内容区 = 版式正文占位符的几何并集**；没有正文占位符时用标题下方 0.15in 到页脚上方的内缩区域。图文分栏在内容区内切分，正文占位符只缩小不删除。
3. **占位符继承优先**：标题/正文写入版式占位符，继承母版的字体、字号、颜色、项目符号；没有占位符才添加原生文本框。图片优先填入版式图片占位符。
4. **母版/版式/theme 字节级不改**：`template_check.json` 对比构建前后每个 part 的 SHA-256；需要页码时在页面（非母版）添加 `slidenum` 域文本框，位置取版式的页码占位符几何。
5. **主题字体与主题色**：从 `theme1.xml` 读取 major/minor（latin + ea）与 dk1/accent1；标题用 major、正文用 minor、强调用 accent1、正文色用 dk1。主题字体在当前机器未安装时替换为已安装字体并记录。

## 3. 模板准备规范（供提供模板的人）

- 真实的 `.pptx`（含 ≥ 1 个 slideMaster、若干 slideLayout、theme），不要只给图片或 PDF；
- 每种用途至少一个版式，版式名称可读（如 "Title Slide" / "封面"、"Content" / "内容"）；
- 版式内的占位符带几何位置；页脚、Logo、页码放在母版或版式上，不要放在示例页上；
- 需要备注时保留 notesMaster；示例页会被删除，母版/版式/theme 原样保留；
- 4:3 与 16:9 均可；字号阶梯按画布高度自动切换。

## 4. 字体要求

- 优先沿用模板主题字体；替换时使用环境已安装字体：英文 Arial / Calibri / Liberation Sans，中文 Microsoft YaHei / Noto Sans CJK SC / Source Han Sans SC（`fc-list :lang=zh` 或注册表核实）。
- 预览渲染（LibreOffice）对 Georgia、Trebuchet MS、Impact、Arial Black、Garamond、Consolas、Palatino Linotype、Calibri Light、Aptos 的替换宽度不同，用于标题可以，正文应留约 10% 余量；验证给出警告。
- 中英文混排时同时设置 `latin` 与 `ea` 字体，避免回退到默认中文字体导致换行变化。

## 5. 导出设置

- PDF：LibreOffice `soffice --headless --convert-to pdf`（独立 profile 目录）或 PowerPoint COM `SaveAs(pdf)`；PNG：`pdftoppm -r 110 -png` 或 PyMuPDF。
- `render_log.json` 记录渲染器、PDF/PNG 哈希与数量；PDF 页数必须等于 PPTX 页数，且每页一张有效 PNG。
- 导出后逐页查看：字体替换、图片丢失、备注错位（备注在 PPTX 内，PDF 不含备注属正常）、文字溢出、页脚遮挡。
