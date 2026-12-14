# visualization_plan.json 格式

计划描述绘图动作，不包含预制结果。字段名来自实际数据字典/schema。

## 顶层与数据源

```json
{
  "case_id": "DEMO",
  "source": {"path": "/input/actual.csv", "encoding": "utf-8-sig"},
  "units": {"strength": "MPa"},
  "missing_values": ["-999", "N/A"],
  "column_missing_values": {"response": ["ND"]},
  "dedup": {"action": "none", "keys": []},
  "seed": 20261214,
  "style": {
    "formats": ["svg", "png"], "dpi": 300,
    "font_family": "auto", "font_size": 8,
    "panel_width_mm": 89, "panel_height_mm": 60,
    "background": "#FFFFFF"
  },
  "figures": []
}
```

CSV/TSV 可声明 `delimiter`。SQLite 用 `{"path":"/input/actual.db","table":"table_name"}` 或单条只读 `query`。`dedup.action` 支持 none/exact/keys，keys 必须是真实主键；默认不删。单位只从字典填写。

formats 必须含 svg/png，可加 pdf/tiff。dpi 不得低于 300。figure 可用 `panel_width_mm`、`panel_height_mm` 覆盖样式，ncols 控制多面板列数。

## 散点

```json
{"id":"scatter","label":"A","type":"scatter","x":"cement","y":"strength","color":"group"}
```

`color` 可省；最多 8 类，颜色与点形冗余。可加 title/xlabel/ylabel，未给时由字段和单位生成。

## 折线

```json
{"id":"trend","type":"line","x":"time","y":"response","color":"group","x_type":"datetime"}
```

`x_type` 缺省为数值，声明 datetime 才解析日期。y 缺失保留断点。

## 箱线

```json
{"id":"distribution","type":"box","x":"species","y":"sepal_length"}
```

显示原始点、离群点和逐类 n。可选 `significance`，格式见下文。

## 柱状

```json
{
  "id":"means", "type":"bar", "x":"group", "y":"response",
  "aggregation":"mean", "error":"ci95", "raw_points":true,
  "category_order":["control","treatment"]
}
```

aggregation 为 mean/median/sum/count；error 为 none/sd/se/ci95。category_order 可省，缺省按标签排序；若给出必须恰好覆盖所有类别。

## 直方图

```json
{"id":"hist","type":"hist","x":"strength","bins":15,"density":false,"color":"group"}
```

bins 当前为正整数；统一边界和每组计数自动记录。color 可省。

## 相关热图

```json
{"id":"corr","type":"correlation","columns":["cement","water","strength"],"method":"pearson"}
```

method 为 pearson/spearman。色标固定 [-1,1]，每对完整观测 n 写入 plot data。

## 对数轴

散点/折线/箱线/直方图可设 `x_scale:"log"` 或 `y_scale:"log"`。若存在非正值，必须显式：

```json
{"x_scale":"log", "nonpositive":"exclude"}
```

排除行写入 mapping；未声明即失败。柱状图不支持对数轴。

## 显著性证据

箱线/柱状可添加：

```json
"significance":[{
  "x1":"A", "x2":"B", "p":0.001136,
  "label":"p=0.00114",
  "method":"Welch t with Holm correction",
  "evidence":"examples/example_stats.json"
}]
```

p 是实际计算并校正后的数值，evidence 指向真实结果文件。label 由证据生成，禁止只写星号而没有方法/来源。括号高度自动排列，最终仍需查看 PNG 防止遮挡。

## 图注与替代文本

figure 可给任务特定的 `caption` 和 `alt_text`；脚本会追加逐面板统计口径。不要只写“结果如图所示”，图注应能独立说明数据、n、汇总、误差、检验和变换。
