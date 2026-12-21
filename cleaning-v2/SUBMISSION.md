# 提交说明：research-data-cleaning-v3 —— 可回放、可定位的科研汇总表清洗

## 好任务

已发表汇总表转录件中的乱码、哨兵缺失、全角数字、单位混写和重复记录，会改变下游统计输入。此类数据不是原始实验测量，不能用总体分布推断反推“真值”，也不能填补缺失/无效源值。每个字段的修复必须来自数据字典或清洗工单，最终表、质量报告和变更日志必须相互一致。

本作品在 v2 的字典驱动流程上补齐实际复核时会卡住的几处：数据字典到规则的翻译靠 Agent 逐列手敲（易抄错、耗请求预算）、仪器导出的 xlsx 无法直接读、已发表表格末尾的 "Note:" 说明行会让引擎拒绝整张表、报告缺少字段级问题清单与可视图、多表任务缺少主键对齐核对。

## 好作品

标准流程：读取 task/case/output_contract 与字典、单位/QC 规则、工单 → 原始快照和 profile → **从数据字典起草 rules.json** 并按工单修订 → 确定性 clean → 一致性检查 → 独立回放 → **多表主键对齐** → /app/output/result.json。

核心能力：

1. **无推断修复**：禁止 imputation；QC 超范围、未声明单位、不可解析值和重复冲突默认保留原值并 flag。汇总表不用于反推总体统计。
2. **字典驱动起草（v3）**：`draft_rules.py` 读取 CSV/TSV/xlsx/JSON/Markdown 数据字典，按列名别名识别字段/类型/单位/范围/缺失码/主键，生成每条带 `source` 的规则草稿；范围默认 `pre_conversion`；不猜换算因子、乱码模式与编码，全部列入 `_draft.todo` 由 Agent 按工单补齐。
3. **多格式输入（v3）**：`table_io.py` 以标准库解析 xlsx（存储值、可选 sheet）、Markdown 管道表与各类文本表；profile 同步支持并给出 `suspected_note_rows`。
4. **脚注行显式排除（v3）**：`footer_pattern` / `skip_rows` 把表尾说明行整段排除，每条排除行原文写入 change_log；qc 记录 `rows_in_raw / note_rows_excluded / rows_in`，一致性检查按日志重算。未声明时错位行仍被拒绝，不会静默丢行。
5. **严格规则预检**：未知规则列、输入/输出重名、ragged rows、不完整 unit_map、非法 QC 口径和关闭冲突标记均非零退出。
6. **十进制与单位口径**：Decimal 换算并留 `__raw`；`unit_map` 支持同一列显式声明的混合单位，未知单位不猜；range_basis 明确 pre/post conversion。
7. **字段级证据与问题清单**：变更日志含 change_id、source_row、record_id、raw/new、rule/action 和 rule_source；row_lineage 将每个最终行映射到原始行；`field_issue_list` 逐字段列出问题、已执行动作与未决项；`qc_missing.svg` 给出逐字段缺失率前后对比。
8. **重复冲突留证**：键 trim/casefold，可选 NFKC；同键非键字段不同会逐字段记录 dedup_conflict，即使工单要求删除后续重复，也不抹去冲突证据。
9. **三层一致性**：check_consistency 按最终表重算缺失、动作计数、脚注排除数、字段清单与 SHA256（含 qc 图）；verify_replay 用原输入+规则临时重跑，逐字节比较 cleaned/change_log/row_lineage/qc_missing.svg 和规范化 qc；`check_keys.py` 报告多表键覆盖差异，只报告不自动连接。
10. **运行溯源**：保存 rules_snapshot、run_log、输入/规则/结果/日志/lineage/图哈希；无随机数、无第三方依赖、无联网安装。

参考公开项目的流程分层与失败关闭原则：https://github.com/lytssaa/data-cleaning-skill ，https://github.com/K-Dense-AI/claude-scientific-skills/tree/main/skills/exploratory-data-analysis 。实现使用 Python 标准库独立完成，未复制其代码。v3 的全部新增均为可选或建议性：不使用新字段时，cleaned/change_log/row_lineage 与 v2 引擎逐字节一致（有回归测试锁定）。

## 好效果

仅报告真实合成验证，不提交正式案例答案、白板或预测分数。

- **25/25 测试通过**（v2 的 18 项 + v3 新增 7 项：xlsx 读取与 profile、脚注行排除/日志/回放、字典草稿（Markdown，含不猜因子断言）、跨表键对齐、字段清单与图的一致性及篡改检出、默认路径与 v2 产物逐字节一致、xlsx 多 sheet 选择与缺失 sheet 拒绝）。
- **空环境验证**：在未安装任何第三方包的全新 venv 中，profile → draft_rules → clean → consistency → replay 与全部 25 项测试通过。
- v3 自测过程真实发现并修复 3 个缺陷：OOXML 单元格类型属性误用 `type`（应为 `t`）导致 xlsx 读空；Markdown 字典前的标题行使表格未被识别；缺失码列中 `N/A` 被按 `/` 拆分并当作空白过滤。
- 示例真实运行 7→7 行、15 条变更/标记；`-999` 归一缺失但未填补，真值 0 保留；混合单位、未知单位、重复冲突、行 lineage、结果篡改和规则错误均有专门测试。
- 独立回放与一致性检查均退出 0；重复运行的 cleaned/change_log 完全一致，qc 仅生成时间不同。
- 仍有限制：xlsx 读取取存储值，不应用 Excel 显示格式，日期保持序列数；字典列名需能被别名表识别（支持中英文常见写法），否则需 Agent 手写规则；`check_keys.py` 只报告不对齐，不做连接。

这些结果证明合成场景下的机制正确性与可靠性，不宣称平台成绩必然提升。正式 3 案例及基础 Agent 对照由平台统一运行。
