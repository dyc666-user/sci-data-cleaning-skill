# 统一 pipeline_plan.json

计划是执行输入，不是预制结果。相对路径以计划文件所在目录解析；发布时另存路径解析后的计划。

## 顶层

```json
{
  "case_id":"DEMO",
  "input_dir":"/input",
  "source":{"path":"/input/actual.csv","encoding":"utf-8-sig"},
  "units":{"strength":"MPa"},
  "missing_values":["-999"],
  "column_missing_values":{"response":["ND"]},
  "dedup":{"action":"none","keys":[]},
  "alpha":0.05,
  "seed":20261214,
  "analyses":[],
  "style":{"formats":["svg","png"],"dpi":300,"font_family":"auto","panel_width_mm":89,"panel_height_mm":60},
  "figures":[]
}
```

source 为 CSV/TSV、表格型 JSON/JSONL，或 SQLite `{"path":"actual.db","table":"actual_table"}` / 单条只读 `query`。dedup.action 为 none/exact/keys；keys 需真实主键。至少有一个 analysis 或 figure。

## 统计分析

描述统计：

```json
{"id":"desc","type":"descriptive","columns":["strength","cement"],"by":"group"}
```

独立组比较可显式 `"groups":["A","B"]`：引擎只分析这些组并保持顺序，未请求组进入 observation_accounting；无可用观测的指定组会明确失败。

```json
{"id":"compare","type":"group_compare","outcome":"strength","group":"group","design":"independent","method":"auto","alternative":"two-sided","posthoc":true}
```

两组 auto=Welch t；多组 auto=Welch ANOVA。可选 student_t、mannwhitney、welch_anova、one_way_anova、kruskal。ANOVA 事后为 Welch t+Holm；经典 one_way_anova 可显式 `posthoc:"tukey"`；Kruskal 后 Mann–Whitney+Holm。

配对两组：

```json
{"id":"paired","type":"group_compare","design":"paired","outcome":"score","group":"time","subject":"participant_id","method":"paired_t"}
```

也可 wilcoxon；每个 subject-time 只能一行且恰两个条件。可显式 groups 选择两个条件；不完整 subject、缺失/无效 outcome 和其他条件分别计入 observation_accounting。

相关：

```json
{"id":"corr","type":"correlation","x":"cement","y":"strength","method":"pearson"}
```

方法 pearson/spearman，成对完整观测，报告 CI 与 n。

OLS：

```json
{"id":"model","type":"regression","outcome":"strength","predictors":["cement","water","age"]}
```

当前预测变量按数值处理；分类编码需任务依据。输出系数、CI、诊断和真实残差图。

列联表：

```json
{"id":"table","type":"contingency","row":"group","column":"outcome_category"}
```

报告 Pearson 卡方和 Cramer V，不自动合并稀疏类别。

## 可视化

figure 含 id、ncols、caption、可选 alt_text 和 panels。面板自动编号 A/B/C…，也可显式 label。

面板可用 `where` 做显式等值筛选，并保留排除的原始行：

```json
{"id":"b","type":"box","x":"species","y":"sepal_length","where":{"species":["setosa","versicolor"]}}
```

若同一 group/outcome 的统计分析显式指定 groups，对应箱线/柱状图 where 的集合必须完全一致；category_order 只排序，不能替代 where 筛选。mapping 记录 filter、n_before_filter、n_after_filter 和 filter_excluded_source_rows。

散点：

```json
{"id":"s","type":"scatter","x":"cement","y":"strength","color":"group"}
```

折线：

```json
{"id":"l","type":"line","x":"time","y":"response","color":"group","x_type":"datetime"}
```

箱线：

```json
{"id":"b","type":"box","x":"species","y":"sepal_length"}
```

柱状：

```json
{"id":"m","type":"bar","x":"group","y":"response","aggregation":"mean","error":"ci95","raw_points":true}
```

aggregation=mean/median/sum/count；error=none/sd/se/ci95；零基线，原始点默认显示。

直方图：

```json
{"id":"h","type":"hist","x":"strength","bins":15,"density":false,"color":"group"}
```

相关热图：

```json
{"id":"hm","type":"correlation","columns":["cement","water","strength"],"method":"pearson"}
```

对数轴设 `x_scale:"log"` / `y_scale:"log"`；非正值需显式 `nonpositive:"exclude"` 并记录。柱状图不支持对数轴。分组最多 8 类，颜色辅以点形/线型/纹理。

显著性括号仅用于箱线/柱状，每项包含真实证据：

```json
"significance":[{"x1":"A","x2":"B","p":0.001136,"label":"p=0.00114","method":"Welch t with Holm correction","evidence":"analysis/analysis_results.json"}]
```

p 必须来自当前数据的实际结果，evidence 指向真实文件。若第一轮尚未计算，不得预填；先统计，再以新计划和新目录重跑。

## 统计诊断图与出版图

顶层 figures 是出版图列表。analyze.py 在非空 figures 时也为相关、回归、组比较生成辅助诊断 PNG；二者来源相同但用途不同，均在报告中区分。正式任务不需要出版图时 figures 可为空，统计分析仍可独立交付。
