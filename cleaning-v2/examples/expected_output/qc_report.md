# 数据质量报告（由脚本生成，数字可重算）

- case_id: EXAMPLE-DEMO
- 输入: bohrium\cleaning-v3\examples\example_raw.csv | 格式: csv | 编码: utf-8-sig | 分隔符: ,
- 行数: 输入 7（排除脚注/说明行 0）→ 输出 7 | 变更/标记记录: 15 条
- 缺失值填补: 未执行（按规则禁止 imputation）
- 键重复标记: 1 | 完全重复行(剩余): 0
- 字段级问题清单见 qc_report.json 的 field_issue_list；缺失率图: qc_missing.svg

## 字段级问题清单
| 字段 | 问题 | 已执行动作 | 未决（需人工确认） |
|---|---|---|---|
| sample_id | - | - | - |
| concentration_ugL | missing_before:1, sentinel_values:1, unparseable_numeric:1 | sentinel_to_missing, unit_converted:5 | unparseable_flagged, missing_after:1 |
| yield_percent | out_of_qc_range:1 | - | out_of_range_flagged |
| batch_note | - | - | - |

| 列 | 缺失 | 缺失率 | 哨兵归一 | 单位换算 | 超范围flag | 无法解析flag | 单位未决flag |
|---|---|---|---|---|---|---|---|
| sample_id | 0 | 0.0000 | 0 | 0 | 0 | 0 | 0 |
| concentration_ugL | 1 | 0.1429 | 1 | 5 | 0 | 1 | 0 |
| yield_percent | 0 | 0.0000 | 0 | 0 | 1 | 0 | 0 |
| batch_note | 0 | 0.0000 | 0 | 0 | 0 | 0 | 0 |
