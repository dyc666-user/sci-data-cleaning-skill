# Harbor 运行时契约与故障处置

## 路径与优先级

事实来源依次为 `/input/case.json`、`/input/task.md`、实际论文、模板/起始 deck 和 `environment/resources.yaml`。Skill 位于 `/skills/weekly-skill`，中间文件 `/app/work`，最终文件 `/app/output`。实际案例约束覆盖本 Skill 的通用示例。

预算：64 次模型请求、900 秒、16384 tokens/响应。先保存可打开的 deck、证据表和备注，再渲染和改进。三案例三重复由平台执行，正式对照/白板由平台提供。

## 最终输出

- `presentation.pptx`：真实模板/起始 deck、原生可编辑文字/表格/图片、每页备注；
- `slides.pdf`、`preview/slide-*.png`：从交付 PPTX 实际导出；
- `deck_plan.json`、`evidence_map.json`、`speaker_notes.md`；
- `input_inventory.json`、`deck_manifest.json`、`change_log.json`、`render_log.json`、`verification.json`、`visual_review.json`；
- 编辑任务的 `edit_receipt.json`、`edit_verification.json`、`version_diff.json/.md`、`version_index.json` 与 before/after 快照定位；
- `result.json`：case_id 和 output_contract 全部原字段，真实路径、status、sources、uncertainty/change records。

提交 Skill 包不包含上述二进制产物，只含文本代码、规则、合成示例生成器和文本示意输出。

## 异常处理

| 情况 | 处置 |
|---|---|
| 无论文、加密 PDF、无文本层 | 记录具体文件/错误；按 environment 使用 OCR，仍不可读则 failed/partial，不臆造 |
| 图表无法提取或只有整页扫描 | 渲染对应 PDF 页并裁剪原图；保留页码/图注，无法辨认数值则不写 |
| 模板不存在/损坏 | 不擅自换模板；报告 blocked 或按任务明确允许的回退生成并标限制 |
| layout 名称/索引不存在 | 查看 input_inventory，选择实际 layout；无法满足指定版式则失败，不硬编码默认索引 |
| 起始 deck 页数与计划不同 | adapt 拒绝运行；先按任务书修正页序/页数 |
| 多轮修改/交付版不明确 | 每轮 before/after 快照和 SHA256；命名版本、逐页 diff、回滚后重新渲染 |
| expected_text/box/data 不匹配 | 拒绝局部操作并报告实际值，不模糊选择对象或继续覆盖 |
| 非目标 shape/未触及页面变化 | edit_verification 失败，定位 slide_id/shape_id，从 before 快照回退 |
| 位图无法可靠取数 | 引用原图和图注，不凭空生成曲线或把估读值当数据 |
| 占位符不足 | 在模板内容区添加原生文本框/表格，保持母版、页脚、Logo；空间不足则调整页结构 |
| 引文不匹配、数字无来源、Figure/Table 错位 | verification 失败，回源修正，不降低检查阈值 |
| 长标题/正文溢出 | change_log 记录 fit_estimate 与 overflow_risk；缩短表达或拆页，不改变事实；查看渲染确认。可选 style.auto_fit=true 在下限内自动缩字号 |
| 字体缺失/替换 | 字体安全规则见下节；使用 environment 字体清单和模板主题字体；记录替换并重新渲染，缺字则 partial |
| 模板提示文字残留 | verification 记建议性警告；真实残留则清空未用占位符或填实，不得保留 "Click to add…"/"单击此处…"；确为正常内容则忽略 |
| 图片被拉伸 | verification 记建议性警告；真实拉伸则按素材原生宽高比等比缩放后重新放置 |

## 字体安全（预览可信的字体选择）

LibreOffice/导出环境对缺字会替换，替换字体的宽度可能不同，导致 QA 预览中的"放得下/溢出"与真实 deck 不一致。规则（参考 anthropics/skills pptx，MIT）：

1. 优先沿用模板主题字体（make_deck_plan 已从 theme XML 提取 major/minor 字体写入 style）。
2. 自选字体时用安全清单（预览与 Office 行为一致）：Arial、Calibri、Cambria、Times New Roman、Courier New、Bookman Old Style、Century Schoolbook。
3. Georgia、Trebuchet MS、Impact、Arial Black、Garamond、Consolas、Palatino Linotype、Calibri Light、Aptos 为 QA 不可靠字体：允许用于标题/强调，但容器要留约 10% 余量，且不信任其文本适配估算。
4. 中文正文优先环境已装 CJK 字体（先用 `fc-list :lang=zh` 核实），未核实前不为中文另起名。
5. verify_deck 对 QA 不可靠与安全清单外字体给警告；因字体替换导致渲染缺字时标 partial 并记录。
| 无 Office 渲染器 | 保留 PPTX 和真实 render_log，preview unavailable，整体 partial，不伪造 PDF/PNG |
| PDF 成功但 PNG 数量不符 | 检查 pdftoppm/PyMuPDF 与页数，verification 不通过 |
| 公式为图片 | 保留源公式文本和定位；声明公式本身不可逐字符编辑 |
| 视觉复核未完成 | visual_review=pending，不能声称完整成功 |

公开方法参考：anthropics/skills 的 pptx Skill（MIT）——字体安全清单、占位符提示残留检查、文本溢出纪律（先缩字号到下限、再缩短或拆页）、逐页视觉 QA 清单与 dump_deck 的回读思路，https://github.com/anthropics/skills/tree/main/skills/pptx ；EasySlides 的原生 DrawingML、模板复用和渲染检查思路，https://github.com/Rimagination/easyslides/blob/main/SKILL.md 。本作品使用 python-pptx 独立实现，未复制其代码、二进制模板或声称复现其性能。
