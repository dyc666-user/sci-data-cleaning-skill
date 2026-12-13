# analysis_plan.json 格式

计划是运行输入，不是结果。字段名必须来自实际数据字典/schema。

## 顶层

```json
{
  "case_id": "DEMO-SYNTHETIC",
  "source": {"path": "examples/example_data.csv", "encoding": "utf-8-sig"},
  "units": {"strength": "MPa", "cement": "kg/m^3"},
  "missing_values": ["-999", "N/A"],
  "column_missing_values": {"score": ["ND"]},
  "dedup": {"action": "none", "keys": []},
  "alpha": 0.05,
  "seed": 20261213,
  "figures": true,
  "analyses": []
}
```

- `source.path`：CSV/TSV 或 SQLite 文件。CSV 可给 `encoding`、`delimiter`；delimiter 缺省时 TSV 用制表符，其他由 pandas Python engine 探测。
- SQLite 二选一：`{"path":"/input/data.db","table":"actual_table"}` 或 `{"path":"/input/data.db","query":"SELECT ... FROM actual_table"}`。query 只允许单条 SELECT/WITH，数据库以只读 URI 打开。
- `units`：按实际字段记录字典中的单位，写入报告与结果；不声明时为空，不猜单位。单位换算须依据任务先在计划中明确处理，不能混用不同量纲。
- `missing_values`：全局哨兵；`column_missing_values` 按列追加。空字符串/NaN 总是缺失。
- `dedup.action`：`none`（默认）、`exact` 或 `keys`。`keys` 时必须给真实主键列表；保留排序前首条并记录 source_row。
- `alpha`：双侧 CI 与检验水平；当前引擎只接受双侧推断，避免事后改方向。
- `figures`：默认 true；真实 PNG 由 Matplotlib 渲染。

## 描述统计

```json
{"id":"desc","type":"descriptive","columns":["strength","cement"]}
```

`columns` 缺省则尝试所有列；非数值文本会产生 n=0，应按任务选列。可选 `"by":"group"` 分组描述。

## 独立组比较

```json
{
  "id":"species_comparison", "type":"group_compare",
  "outcome":"sepal_length", "group":"species", "design":"independent",
  "method":"auto", "alternative":"two-sided", "posthoc":true
}
```

- 两组 auto = Welch t；三组及以上 auto = Welch ANOVA。
- 可选独立方法：`welch_t`、`student_t`、`mannwhitney`（两组）；`welch_anova`、`one_way_anova`、`kruskal`（多组）。
- `posthoc=true`：Welch/经典 ANOVA 后对所有组对做 Welch t + Holm；Kruskal–Wallis 后做 Mann–Whitney + Holm。经典 `one_way_anova` 可显式写 `posthoc="tukey"` 使用 Tukey HSD 及同时置信区间；其他方法选择 tukey 会报错。只有两组时无需事后比较。
- 排序后的组顺序写入 group_labels，均值差/效应方向据此解释。

## 配对两组

```json
{
  "id":"pre_post", "type":"group_compare", "design":"paired",
  "outcome":"score", "group":"time", "subject":"participant_id",
  "method":"paired_t"
}
```

`method` 也可为 `wilcoxon`；auto = paired_t。每个 subject-time 只能一行，且仅两个条件。

## 相关

```json
{"id":"cement_strength","type":"correlation","x":"cement","y":"strength","method":"pearson"}
```

方法 `pearson` 或 `spearman`。生成散点图；Pearson 图上加一条 OLS 参考线，不代表因果模型。

## OLS 回归

```json
{
  "id":"strength_model", "type":"regression",
  "outcome":"strength", "predictors":["cement","slag","water","age"]
}
```

预测变量当前均按数值处理；分类变量需先根据任务做有依据的虚拟变量编码并说明参考类。生成残差-拟合值图和残差 Q-Q 图。

## 列联表

```json
{"id":"association","type":"contingency","row":"group","column":"outcome_category"}
```

报告 Pearson 卡方和 Cramer V，不自动合并稀疏类别。

## 多分析计划

把任务要求的对象逐项放入 `analyses`，id 必须唯一且适合作为文件名。不要为追求显著性反复添加替代方法；若任务要求敏感性分析，在 id 和结果解释中明确主分析与敏感性分析。
