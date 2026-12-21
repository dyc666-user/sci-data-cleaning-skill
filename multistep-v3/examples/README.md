# 最小多步骤示例（合成数据，非正式案例）

输入为人工构造的 18 个唯一样品；`-999`、S06 重复行和 S18 高值是人工注入，用于演示缺失、去重与异常保留。不是 UCI 正式案例，输出不代表平台答案或成绩。

## 输入

- `input/example_data.csv`：19 行原始合成表，含一条完全重复记录。
- `example_plan.json`：同一计划定义 3 项统计和 2 张出版图。
- `example_stats.json`：从该合成数据真实计算的 Welch t + Holm 证据；图中 A–B 括号使用校正 p=0.0011363554001152703。

## 调用

从 Skill 根目录：

```bash
python scripts/selftest_v3.py
python scripts/selftest_stats.py
python scripts/selftest_visualization.py
python scripts/selftest.py
python scripts/selftest_v2.py
python scripts/run_pipeline.py --plan examples/example_plan.json \
  --work /tmp/multistep_work --output /tmp/multistep_output
```

也可用一键入口重放等价自动流程（合成案例没有 `case.json` 时，`auto_plan.py` 可从 task/CSV 推断并生成计划）：

```bash
python scripts/auto_pipeline.py --input examples/input --work /tmp/multistep_auto_work \
  --output /tmp/multistep_auto_output
```

断点恢复使用相同 work/output 并加 `--resume`；计划或源变化必须使用新空目录，无 state 时不能 resume 到非空目录。

统计 groups 与图件面板的 where 均显式为 A/B/C；两项组比较和 Pearson 相关均带 observation_accounting，报告嵌入同一账本。

## 实际示例行为

流水线先画像，再按 `-999` 缺失和完全重复去重生成 18 行分析基表；S05 的 score 不填 0，S18 保留。统计输出分组描述、Welch ANOVA、效应量、Holm 事后比较及 Pearson 相关；绘图输出箱线、均值+95% CI 柱状和分组散点。总报告直接嵌入统计报告和图注，不手工转录数字。

完整运行会生成 2 张可编辑 SVG、2 张出版 PNG、2 张统计诊断 PNG，以及清洗表、plot data、mapping、代码、日志和逐文件哈希。第二次相同指纹 `--resume` 跳过画像、统计、统计审计、绘图和图件审计五段。

## 运行时产物

工作副本中的 `examples/work/` 与 `examples/expected_output/` 是为控制提交包体积而移出的开发期完整输出，不随提交包发布；提交包只保留文本输入与计划。完整输出可由上述命令重新生成，运行时会在输出目录写出 SVG/PNG、清洗表、plot data、mapping、代码、日志和逐文件哈希。示例中的审计记录对应生成时运行，不表示对未随包图片再次认证。
