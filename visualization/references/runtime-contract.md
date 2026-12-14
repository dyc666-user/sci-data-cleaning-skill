# Harbor 运行时契约与交付核对

## 输入、路径与预算

- 事实来源：`/input/case.json`、`/input/task.md`、实际数据/字典、统计结果和 `environment/resources.yaml`。
- 输入只读；中间目录 `/app/work`；最终产物 `/app/output`。
- Skill 安装于 `/skills/weekly-skill`，所有资源按 Skill 相对路径调用。
- 预算 64 次模型请求、900 秒、16384 tokens/响应。先画像和计划，再一次运行全图；不要逐点手算或反复无目的重画。

## 输出契约

先用 build_result.py 打印 output_contract。result.json 含 case_id 和原契约全部字段，填真实图件路径、图型理由、误差/显著性数值、输入哈希、SQL、状态和不确定性。不能只写“图已生成”替代契约要求的数值或证据。

status 为 success/partial/failed；部分完成写限制。未运行、字体未知、预览未执行、期刊要求未核实均如实说明，不写预测评分或对照增益。

## 每个案例的交付清单

- result.json
- visualization_plan.json 和实际 query.sql（若用 SQLite）
- figure_manifest.json、run_log.json、change_log.json
- source_data.csv、plot_data/*.csv、mapping/*.json
- captions.md（含替代文本）
- 真实 SVG 与 PNG；任务显式要求时 PDF/TIFF
- visual_audit.json

## 提交作品限制

提交包仅含 Skill、脚本、文本配置、说明和明确标注的合成示例。最多 50 个 UTF-8 文本文件，单文件 500KB，总计 2MB，无符号链接，不含 PDF/PPTX/DOCX/PNG 等二进制，无凭据。运行时的图件二进制允许保留在 /app/output，不等同于提交 Skill 资源包。

正式固定案例、白板、对照与成绩由平台提供；示例不得冒充正式答案。
