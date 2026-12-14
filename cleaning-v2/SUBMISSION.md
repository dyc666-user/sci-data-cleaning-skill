# 提交说明：research-data-cleaning-v2 —— 可回放、可定位的科研汇总表清洗

## 好任务

已发表汇总表转录件中的乱码、哨兵缺失、全角数字、单位混写和重复记录，会改变下游统计输入。此类数据不是原始实验测量，不能用总体分布推断反推“真值”，也不能填补缺失/无效源值。每个字段的修复必须来自数据字典或清洗工单，最终表、质量报告和变更日志必须相互一致。

本作品在旧版字典驱动流程上针对真实复核缺口改进：去重后统计口径、静默空格变化、规则列/输出重名预检、同列混合单位、重复组字段冲突、原始行 lineage，以及同计数篡改无法被旧校验发现的问题。

## 好作品

标准流程：读取 task/case/output_contract 与字典、单位/QC 规则、工单 → 原始快照和 profile → 带 source 的逐字段 rules.json → 确定性 clean → 一致性检查 → 独立回放 → /app/output/result.json。

核心能力：

1. **无推断修复**：禁止 imputation；QC 超范围、未声明单位、不可解析值和重复冲突默认保留原值并 flag。汇总表不用于反推总体统计。
2. **严格规则预检**：未知规则列、输入/输出重名、ragged rows、不完整 unit_map、非法 QC 口径和关闭冲突标记均非零退出。
3. **十进制与单位口径**：Decimal 换算并留 `__raw`；`unit_map` 支持同一列显式声明的混合单位，未知单位不猜；range_basis 明确 pre/post conversion。
4. **字段级证据**：变更日志含 change_id、source_row、record_id、raw/new、rule/action 和 rule_source；row_lineage 将每个最终行映射到原始行。
5. **重复冲突留证**：键 trim/casefold，可选 NFKC；同键非键字段不同会逐字段记录 dedup_conflict，即使工单要求删除后续重复，也不抹去冲突证据。
6. **两层一致性**：check_consistency 按最终表重算缺失、动作计数和 SHA256；verify_replay 用原输入+规则临时重跑，逐字节比较 cleaned/change_log/row_lineage 和规范化 qc。
7. **运行溯源**：保存 rules_snapshot、run_log、输入/规则/结果/日志/lineage 哈希；无随机数、无第三方依赖、无联网安装。

参考公开项目的流程分层与失败关闭原则：https://github.com/lytssaa/data-cleaning-skill ，https://github.com/K-Dense-AI/claude-scientific-skills/tree/main/skills/exploratory-data-analysis 。实现使用 Python 标准库独立完成，未复制其代码。

## 好效果

仅报告真实合成验证，不提交正式案例答案、白板或预测分数。

- Round 1 基线复现：去重后报告与最终表不一致；数值空格无日志；输出重名/未知规则列被接受；将结果 2 篡改为 999 仍通过旧计数校验。零字节与仅表头输入正常，不误报缺陷。
- Round 2：**14/14 测试通过**，覆盖严格预检、最终表统计、QC 换算口径、Decimal、哈希、回放、空表、重复运行和 output_contract。
- Round 3 首次运行发现测试误把 `1000.000` 当作不等于 `1000`，改用 Decimal 比较；第二次发现 `kg/L` 被误匹配为 `g/L` 后缀，修复字母边界；最终 **18/18 测试通过**。
- 示例真实运行 7→7 行、15 条变更/标记；`-999` 归一缺失但未填补，真值 0 保留；混合单位、未知单位、重复冲突、行 lineage、结果篡改和规则错误均有专门测试。
- 独立回放与一致性检查均退出 0；重复运行的 cleaned/change_log 完全一致，qc 仅生成时间不同。

这些结果证明合成场景下的机制正确性与可靠性，不宣称平台成绩必然提升。正式 3 案例及基础 Agent 对照由平台统一运行。
