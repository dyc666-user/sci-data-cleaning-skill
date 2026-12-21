# 示例数据字典（合成，仅为接口示意，非正式案例材料）

| 字段 | 名称 | 单位 | 类型 | 最小值 | 最大值 | 缺失值 | 主键 | 说明 |
|---|---|---|---|---|---|---|---|---|
| sample_id | 样品编号 |  | text |  |  |  | 是 | 人工构造的样品键；存在大小写/空格近似重复 |
| conc_mgL | 浓度 | mg/L | numeric | 0 | 100000 | -999, N/A |  | 仪器导出，可能带千分位或科学计数法 |
| yield_pct | 收率 | % | numeric | 0 | 100 | -999 |  | 可能含全角数字 |
| batch_note | 批次备注 |  | text |  |  |  |  | 自由文本，可能含乱码 |

用法：`python scripts/draft_rules.py --dictionary examples/example_dictionary.md --input examples/example_raw.csv --out /tmp/rules_draft.json`。
草稿只翻译字典已给出的信息（类型、来源单位、范围、缺失码、主键），**不猜测**单位换算因子与编码；
`_draft.todo` 列出需按工单补齐的项（如 mg/L→µg/L 的换算、乱码修复模式、页脚行）。
