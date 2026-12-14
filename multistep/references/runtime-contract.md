# Harbor 运行时契约与交付

## 输入和预算

事实来源是 `/input/case.json`、`/input/task.md`、实际数据/字典与 `environment/resources.yaml`。输入只读，work/output 分开；最终产物在 `/app/output`，Skill 位于 `/skills/weekly-skill`。

预算为 64 次模型请求、900 秒、16384 tokens/响应。先用一个计划批量执行，避免逐点手算；失败时利用检查点，不盲目从头重跑。尽早发布部分产物。

## result.json

先打印 output_contract。result.json 必须包含 case_id 与原契约全部字段，填真实统计值、图件/代码路径、清洗规则、输入/SQL/来源、状态和不确定性。partial 写明限制；未执行、预览缺失、字段无法解释分别说明。不能编造软件状态、正式答案、白板或成绩。

## 流水线产物

至少保留：input inventory、pipeline plan/state/audit/manifest、清洗表与 change log、analysis results/report/log、真实图件与 plot data/mapping/captions/visual audit、总报告、代码和各步骤日志。运行时 PNG/SVG 等二进制允许在 /app/output 保留。

## 提交作品包

只提交 Skill 与必要文本资源，不含正式案例、预写答案、白板或成绩。最多 50 个 UTF-8 文本文件，单文件 500KB，总计 2MB，无符号链接，不含 PDF/PPTX/DOCX/PNG 等二进制，不含凭据。最小示例必须标注合成，文本示意输出不能冒充本次平台运行。

根目录需 SKILL.md、SUBMISSION.md 和 GITHUB_URL.txt（公开核验后写入直达本题目录链接）。
