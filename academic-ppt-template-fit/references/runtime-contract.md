# Harbor 运行时契约

## 路径与优先级

事实来源依次为 `/input/case.json`、`/input/task.md`、实际论文、模板/起始 deck 和 `environment/resources.yaml`。Skill 位于 `/skills/weekly-skill`，中间文件 `/app/work`，最终文件 `/app/output`。实际案例约束覆盖本 Skill 的通用示例。

预算：64 次模型请求、900 秒、16384 tokens/响应。步骤 2（prepare）与步骤 5（finish）各约 30–90 秒；先保存可打开的 deck，再渲染和改进。三案例三重复由平台执行，正式对照/白板由平台提供。

## 依赖

必需：Python ≥ 3.8 标准库；poppler 的 `pdftotext`、`pdftoppm`（论文文本与 PNG）。可选：python-pptx（缺失时自动改用 `ooxml_build.py`）、PyMuPDF（缺失时用 poppler）、LibreOffice 或 PowerPoint（缺失时预览 unavailable，整体 partial）、Pillow（缺失时不做像素去白边）。

## 最终输出（`/app/output`）

- `presentation.pptx`：真实模板/起始 deck、原生可编辑文字/表格/图片、每页备注；
- `slides.pdf`、`preview/slide-*.png`：从交付 PPTX 实际导出，`render_log.json` 记录渲染器与哈希；
- `deck_plan.json`、`evidence_map.json`、`speaker_notes.md`：页级计划、证据映射、讲稿；
- `template_check.json`：母版/版式/theme 哈希对比与逐页版式/占位符使用；
- `consistency_report.json`、`page_deviation.json`、`verification.json`：批量一致性、逐页偏差、自动验证；
- `input_inventory.json`、`deck_manifest.json`、`change_log.json`、`issues.json`、`run_log.json`、`visual_review.json`；
- `result.json`：case_id 和 output_contract 全部原字段，真实路径、status、sources、uncertainty、limitations。

提交的 Skill 包不包含上述二进制产物，只含文本代码、规则、合成示例生成器和文本示意输出。

## 异常处理

完整矩阵见 `references/exceptions.md`；版式、字体与导出规则见 `references/style-rules.md`。原则：识别 → 按矩阵处置 → 写入 `issues.json`/`verification.json`/`result.limitations` → 状态如实为 partial 或 failed。

## 公开方法参考

anthropics/skills 的 pptx Skill（MIT，https://github.com/anthropics/skills/tree/main/skills/pptx ）：字体安全清单、占位提示残留检查、文本溢出纪律、逐页视觉 QA 清单。python-pptx 文档：占位符继承与 latent 占位符语义。本作品使用 python-pptx 与标准库 OOXML 独立实现，未复制其代码、二进制模板或声称复现其性能。
