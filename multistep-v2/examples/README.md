# 最小多步骤示例（合成数据，非正式案例）

输入为人工构造的 18 个唯一样品；`-999`、S06 重复行和 S18 高值是人工注入，用于演示缺失、去重与异常保留。不是 UCI 正式案例，输出不代表平台答案或成绩。

## 输入

- `input/example_data.csv`：19 行原始合成表，含一条完全重复记录。
- `example_plan.json`：同一计划定义 3 项统计和 2 张出版图。
- `example_stats.json`：从该合成数据真实计算的 Welch t + Holm 证据；图中 A–B 括号使用校正 p=0.0011363554001152703。

## 调用

从 Skill 根目录：

```bash
python scripts/selftest_stats.py
python scripts/selftest_visualization.py
python scripts/selftest.py
python scripts/selftest_v2.py
python scripts/run_pipeline.py --plan examples/example_plan.json \
  --work /tmp/multistep_work --output /tmp/multistep_output
```

断点恢复使用相同 work/output 并加 `--resume`；计划或源变化必须使用新空目录，无 state 时不能 resume 到非空目录。

统计 groups 与图件面板的 where 均显式为 A/B/C；两项组比较和 Pearson 相关均带 observation_accounting，报告嵌入同一账本。

## 实际示例行为

流水线先画像，再按 `-999` 缺失和完全重复去重生成 18 行分析基表；S05 的 score 不填 0，S18 保留。统计输出分组描述、Welch ANOVA、效应量、Holm 事后比较及 Pearson 相关；绘图输出箱线、均值+95% CI 柱状和分组散点。总报告直接嵌入统计报告和图注，不手工转录数字。

完整运行会生成 2 张可编辑 SVG、2 张出版 PNG、2 张统计诊断 PNG，以及清洗表、plot data、mapping、代码、日志和逐文件哈希。第二次相同指纹 `--resume` 跳过画像、统计、统计审计、绘图和图件审计五段。

## expected_output/

工作副本保留开发时由本作品真实生成的完整输出。提交包为控制体积，仅摘录总报告、流水线状态/审计、输入画像、统计结果、图件 manifest 和图注等核心文本，不包含 SVG/PNG，也不重复打包代码、日志、plot data 或发布清单；完整文件可由上述命令重新生成。提交摘录中的审计记录对应当时完整运行，不表示对摘录中未包含的图片再次认证。
