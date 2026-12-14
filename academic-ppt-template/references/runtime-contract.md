# Harbor 运行时契约与故障处置

## 路径与优先级

事实来源依次为 `/input/case.json`、`/input/task.md`、实际论文、模板/起始 deck 和 `environment/resources.yaml`。Skill 位于 `/skills/weekly-skill`，中间文件 `/app/work`，最终文件 `/app/output`。实际案例约束覆盖本 Skill 的通用示例。

预算：64 次模型请求、900 秒、16384 tokens/响应。先保存可打开的 deck、证据表和备注，再渲染和改进。三案例三重复由平台执行，正式对照/白板由平台提供。

## 最终输出

- `presentation.pptx`：真实模板/起始 deck、原生可编辑文字/表格/图片、每页备注；
- `slides.pdf`、`preview/slide-*.png`：从交付 PPTX 实际导出；
- `deck_plan.json`、`evidence_map.json`、`speaker_notes.md`；
- `input_inventory.json`、`template_profile.json`、`template_check.json`、`deck_manifest.json`、`change_log.json`、`render_log.json`、`verification.json`、`visual_review.json`；
- 编辑任务的 `edit_receipt.json`、`edit_verification.json`、`version_diff.json/.md`、`version_index.json` 与 before/after 快照定位；
- `result.json`：case_id 和 output_contract 全部原字段，真实路径、status、sources、uncertainty/change records。

提交 Skill 包不包含上述二进制产物，只含文本代码、规则、合成示例生成器和文本示意输出。

## 异常处理

| 情况 | 处置 |
|---|---|
| 无论文、加密 PDF、无文本层 | 记录具体文件/错误；按 environment 使用 OCR，仍不可读则 failed/partial，不臆造 |
| 图表无法提取或只有整页扫描 | 渲染对应 PDF 页并裁剪原图；保留页码/图注，无法辨认数值则不写 |
| 模板不存在/损坏 | 不擅自换模板；报告 blocked 或按任务明确允许的回退生成并标限制 |
| layout 名称/索引不存在 | 查看 input_inventory/template_profile，选择实际 layout；无法满足指定版式则失败，不硬编码默认索引 |
| layout_role/placeholder 映射错误 | 报告页码、role、idx 和实际类型；不换成无继承的悬浮对象冒充模板适配 |
| 最低字号仍溢出/对比度不足 | 改页级内容或版式，继续缩字/降低阈值均禁止；template_check 失败 |
| 整册标题/页脚不一致 | 按 layout 分组定位偏差页，批量修正后重新渲染全部页面 |
| 图片被拉伸或未声明裁切 | 改 contain 或声明受控 crop；坐标轴/图例被裁时换版式 |
| 起始 deck 页数与计划不同 | adapt 拒绝运行；先按任务书修正页序/页数 |
| 多轮修改/交付版不明确 | 每轮 before/after 快照和 SHA256；命名版本、逐页 diff、回滚后重新渲染 |
| expected_text/box/data 不匹配 | 拒绝局部操作并报告实际值，不模糊选择对象或继续覆盖 |
| 非目标 shape/未触及页面变化 | edit_verification 失败，定位 slide_id/shape_id，从 before 快照回退 |
| 位图无法可靠取数 | 引用原图和图注，不凭空生成曲线或把估读值当数据 |
| 占位符不足 | 在模板内容区添加原生文本框/表格，保持母版、页脚、Logo；空间不足则调整页结构 |
| 引文不匹配、数字无来源、Figure/Table 错位 | verification 失败，回源修正，不降低检查阈值 |
| 长标题/正文溢出 | 改页级信息层级、缩短表达而不改变事实；查看渲染，不用自动缩成微字 |
| 字体缺失/替换 | 使用 environment 字体清单和模板字体；记录替换并重新渲染，缺字则 partial |
| 无 Office 渲染器 | 保留 PPTX 和真实 render_log，preview unavailable，整体 partial，不伪造 PDF/PNG |
| PDF 成功但 PNG 数量不符 | 检查 pdftoppm/PyMuPDF 与页数，verification 不通过 |
| 公式为图片 | 保留源公式文本和定位；声明公式本身不可逐字符编辑 |
| 视觉复核未完成 | visual_review=pending，不能声称完整成功 |

公开方法参考：EasySlides 的原生 DrawingML、模板复用和渲染检查思路，https://github.com/Rimagination/easyslides/blob/main/SKILL.md 。本作品使用 python-pptx 独立实现，未复制其二进制模板或声称复现其性能。
