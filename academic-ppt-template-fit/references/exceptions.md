# 异常矩阵：识别、处置与记录

每条异常都写入 `/app/output/issues.json`（构建阶段）、`verification.json`（验证阶段）和 `result.json` 的 `limitations`；状态相应为 `partial`。不静默换模板、不伪造产物。

| 情况 | 识别方式 | 处置 | 记录位置 |
|---|---|---|---|
| 无 python-pptx | `import pptx` 失败 | 自动改用标准库 OOXML 构建器 `ooxml_build.py`，产物文件相同。模板无 notesMaster 时：python-pptx 路径新增 notesMaster 与配套 theme（记录在 `template_check.added_parts`），OOXML 路径不新增、备注只写 `speaker_notes.md` | `run_log.builder`、`deck_manifest.notes_in_pptx`、`result.limitations` |
| 模板缺失/损坏 | `inspect_inputs` 记录 `error`；`zipfile` 无法打开 | 不擅自换模板；按任务明确允许的回退（如任务书指定备用模板）生成并标限制，否则 `failed` | `input_inventory.errors`、`result.limitations` |
| 指定版式不存在 | `choose_layout` 抛 ValueError | 回退到内容版式（角色 content），继续构建 | `issues.json: LAYOUT_MISSING` |
| 版式无正文占位符 | `body_placeholder()` 为空 | 在内容区添加原生文本框 `Body`，母版、页脚、Logo 不动 | `issues.json: PLACEHOLDER_MISSING` |
| 起始 deck 页数 ≠ 计划页数 | adapt 模式校验 | 拒绝构建，退出码 1；先修正页序/页数 | 终端 `ERROR` |
| 页数违反 exact/min/max | 构建前校验 | 拒绝构建，退出码 1 | 终端 `ERROR` |
| 论文无文本层 / 加密 | `page_text_characters ≈ 0` / `encrypted` | 按 environment 使用 OCR；仍不可读则 `partial/failed`，不臆造内容 | `extraction.json`、`figures.json.warnings` |
| 原图提取失败或低置信 | `figures.json` 的 `confidence=low`、`method=page-image` | 结果页改用原生表格/文字呈现数据；或渲染整页并明确标注；在 uncertainty 说明 | `result.uncertainty.low_confidence_figures` |
| 图源文件缺失 | `add_image` 找不到文件 | 放置带说明的原生占位文本框 `[Figure N: source image unavailable]`，不放损坏图片 | `issues.json: FIGURE_SOURCE_MISSING` |
| 文本溢出 | `estimate_fit` 估算高度 > 框高 | 正文/文本框在 `min_font_size` 内自动缩字号；仍超出则提示缩短或拆页；标题不自动缩 | `issues.json: TEXT_OVERFLOW`、`verification: TEXT_OVERFLOW_RISK`、`page_deviation.fonts_shrunk` |
| 字号低于下限 | 验证读取每个 run 的 `sz` | 失败，回计划修改 | `verification: FONT_TOO_SMALL` |
| 主题字体未安装 | `installed_fonts()` 对照 | 替换为已安装字体（中文优先 Microsoft YaHei / Noto Sans CJK），写入计划 notes；渲染后逐页确认无缺字 | `deck_plan.notes`、`result.uncertainty.font_substitutions` |
| 字体在导出环境替换 | 渲染后目视检查 | 记录替换并重新渲染；缺字则 `partial` | `visual_review.json` |
| 图片被拉伸 | 放置宽高比 vs 原图宽高比差 > 3% | 验证失败；构建器本身只做等比 contain | `verification: IMAGE_STRETCHED` |
| 模板提示文字残留 | 正则匹配 "Click to add…/单击此处…" 等 | 验证失败；清空或填实占位符后重建 | `verification: PLACEHOLDER_RESIDUE` |
| 母版/版式/theme 被改 | 构建前后 part 哈希对比 | 验证失败；不得通过修改母版来"修版式" | `template_check.json`、`verification: TEMPLATE_CHANGED` |
| 无 Office 渲染器 | 无 soffice 且非 Windows/无 PowerPoint | 保留 PPTX 与真实 `render_log.json`（preview unavailable），整体 `partial`，不伪造 PDF/PNG | `render_log.json`、`result.limitations` |
| PDF 成功但 PNG 数量不符 | `render_deck` 统计 | 验证失败；检查 pdftoppm/PyMuPDF | `verification: RENDER_INCOMPLETE` |
| 标题位置/字号阶梯/页脚/页码不一致 | `consistency_report.json` | 警告并列出页码；修正计划后重建 | `verification.warnings` |
| 引文不匹配 / 数字无来源 / 图号错位 | 逐条 quote 与数字核验 | 失败；回源修正，不降低阈值 | `verification: QUOTE_MISMATCH / NUMBER_UNSUPPORTED / REF_MISMATCH` |
| 公式为图片 | 计划中声明 | 保留源公式文本与定位；声明不可逐字符编辑 | `result.limitations` |
| 视觉复核未完成 | 无 `visual_review.json` 或 `status != done` | `result.status=partial`，列明 | `result.limitations` |
