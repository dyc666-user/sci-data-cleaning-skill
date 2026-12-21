# Harbor 运行时契约对照

## 输入

- `/input/case.json`：含 `case_id` 与 `output_contract`（最终 result.json 必须包含的字段清单）。用 `build_result.py --show-contract` 查看。
- `/input/task.md`：任务说明与清洗工单；可能另有数据字典、单位/QC 规则、原始表文件（CSV/TSV/xlsx/Markdown 均可读）。先 `ls /input` 确认实际文件，不假设文件名与内容。
- 材料是"已发表汇总表的转录件 + 注入故障"，**不是原始实验数据**：不要由汇总表反推总体统计量，不要填补缺失/无效源值。
- 不存在预设的 `quality-gold.md` 之类的标准答案文件；不要去找也不要伪造。

## 工作区与产出

- 中间产物放 `/app/work`（快照 `/app/work/snapshot/`、profile、rules 草稿与定稿、clean_*）。
- 最终交付放 `/app/output`：
  - `result.json` — 含 `case_id` + output_contract 全部字段；`status` ∈ success/partial/failed；partial 必须写明限制。
  - 清洗结果表（UTF-8 CSV）、`qc_report.json/md`（含 `field_issue_list`）、`qc_missing.svg`、`change_log.jsonl`、`row_lineage.json`、`rules_snapshot.json`、`run_log.json`、`replay_check.json`；多表时附 `key_alignment.json`。
  - 若工单要求图表/文档类产物，须附真实渲染的 PDF/PNG 预览（用评测环境提供的渲染工具，不要伪造截图）。

## result.json 填写要点

- 来源定位：每个结论指向具体文件与列/行（如 `cleaned.csv:concentration_ugmL` 或 change_log 记录序号）。
- 不确定性：编码判定依据不足、单位未决、无法解析的值、疑似但未确认的重复组，逐条列出。
- 变更记录：change_log 含 record_id/rule_source，qc 含输入、规则、结果、日志和 lineage SHA256；check_consistency 与 verify_replay 均通过。
- 不写入任何基准分数、排名或"预期成绩"——评分由平台进行。

## 预算管理（64 请求 / 900 秒 / 16384 tokens）

1. 第 0–1 步一次完成：列目录 + 读工单/字典 + 全部表格画像。
2. 第 2 步先用 `draft_rules.py` 从字典起草，再只对 `_draft.todo` 逐项按工单补齐；不要把整张表贴进上下文，不要逐列手敲规则。
3. 第 3–4 步脚本执行 + 自检，失败时只把错误摘要与相关行带入下一轮。
4. 第 5 步组装 result.json；先保证诚实完整交付，再迭代细节。

## 评分关注点对照（公开评分维度）

- 实际效果：五类处理（缺失、异常、重复、格式/单位、质量报告）按字典真正完成；报告数字与结果表一致（第 4 步自检保证）；`field_issue_list` 给出字段级问题清单。
- 创新增益：字典驱动的字段级规则起草（每条规则可追溯到字典条目）、脚注行显式排除、跨表主键对齐报告、报告/清单/图一致性自检。
- 可核验：快照 + rules.json + change_log + 脚本可复跑（verify_replay 逐字节比较）。
- 可靠体验：空表、乱码、xlsx、脚注行、单位不明、主键冲突等按 SKILL.md 异常表处置，不崩溃、不静默。
