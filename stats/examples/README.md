# 最小调用示例（合成数据，非正式案例）

本例仅展示接口和统计流程。18 个唯一受试编号为人工构造，数值不来自 UCI 或平台正式案例；其中 `-999` 是人工缺失哨兵，S06 的重复行和 S18 的高值是人工注入，用于演示规则记录和异常候选定位。示意结果不是正式案例答案或评测成绩。

从 Skill 根目录运行：

```bash
python scripts/analyze.py --plan examples/example_plan.json --outdir /tmp/research_stats_demo
python scripts/check_analysis.py \
  --results /tmp/research_stats_demo/analysis_results.json \
  --cleaned /tmp/research_stats_demo/cleaned.csv \
  --report /tmp/research_stats_demo/report.md
```

输入：`example_data.csv`；计划：`example_plan.json`。计划将 `-999` 转为缺失、对完全重复行保留首条，依次执行分组描述、默认 Welch ANOVA + Holm 两两比较、Pearson 相关和单预测变量 OLS。

`expected_output/` 是开发时用本作品脚本真实生成的文本产物：`analysis_results.json`、`report.md`、`cleaned.csv`、`change_log.json`、`run_log.json`。PNG 图在运行时产生，但提交包按题面只收文本，故不包含二进制图片；脚本会在实际运行目录生成真实 PNG。

解读输出时必须保留以下口径：S05 的 score 缺失未填 0；重复 S06 只保留一条；S18 只是 IQR 异常候选，未自动删除；组间差值方向按字母排序后的组标签；Pearson/OLS 使用各自完整观测。示例断言只验证流程与内部一致性，不主张外部科研结论。
