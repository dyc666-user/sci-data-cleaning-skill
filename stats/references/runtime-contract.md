# Harbor 运行时契约与交付核对

## 输入与预算

- 事实来源：`/input/case.json`、`/input/task.md`、实际 CSV/JSON/SQLite 和字典；资源以 `environment/resources.yaml` 为准。
- 工作目录 `/app/work`，最终目录 `/app/output`。输入只读，不覆盖。
- 预算 64 次模型请求、900 秒、单次响应 16384 tokens（含推理）。用脚本完成全表计算，模型只读画像、计划、结果摘要与错误，不逐行手算。
- 评测安装路径 `/skills/weekly-skill`；资源必须按 Skill 相对路径调用。

## 推荐请求分配

1. 一次读取任务、case 契约、字典并列输入。
2. 一次运行画像并查看关键摘要；SQLite 同时确认 schema 与查询。
3. 写计划并执行；错误只抽取具体字段/错误文本，不全量粘贴数据。
4. 自查后复制产物，按契约填 result_values。
5. 若剩余预算允许，再核对数字、图和解释。先保存诚实的 partial，再增量改善。

## result.json

用 `build_result.py --show-contract` 读取实际契约，不推测字段名。`result_values.json` 中：

- 主结果填实际统计量、df、p、效应量和 CI；不仅写“见报告”。
- 来源定位到输入文件哈希、SQLite 表/SQL、字段与分析 id。
- 清洗口径包括缺失、排除数、重复规则、异常候选和完整案例 n。
- 状态只写 success/partial/failed；失败项给真实错误，partial 给限制。
- 不写基准分数、对照表现或未运行的软件版本。

## 交付清单

- `result.json`（契约全字段与 case_id）
- `analysis_results.json`（精确数值）与 `report.md`（人读）
- `analysis_plan.json`、`query.sql`（若用 SQL）
- `cleaned.csv`、`change_log.json`、`run_log.json`
- 任务要求的 PNG 图（真实渲染，文件存在）

## 提交作品限制

提交包只含 Skill、文本脚本、文本配置、说明和明确标注的合成示例；最多 50 个 UTF-8 文本文件，单文件 500KB，总计 2MB，无符号链接，无二进制 PPT/PDF/DOCX，无凭据。正式固定案例、白板、对照和成绩由平台提供，不在作品内预制答案。
