# 最小调用示例（合成数据，非正式案例）

本例 18 个唯一样品均为人工构造；`-999`、S06 重复行和 S18 高值是人工注入，用于展示缺失、去重与异常点保留。**不是**平台 UCI 正式案例，输出不代表正式答案或评测成绩。

## 输入与调用

- `example_data.csv`：合成输入。
- `example_plan.json`：3 张图、4 个面板，包含箱线、均值+95% CI 柱状、分组散点和 Pearson 热图。
- `example_stats.json`：从合成数据真实计算的 Welch t + Holm 结果；图 A 的 A–B 括号使用其中 p=0.0011363554001152703。

从 Skill 根目录运行：

```bash
python scripts/selftest.py
python scripts/visualize.py --plan examples/example_plan.json --outdir /tmp/visualization_demo
python scripts/audit_figure.py --outdir /tmp/visualization_demo
```

实际运行生成 3 张可编辑 SVG 和 3 张 300dpi PNG，以及 source data、plot data、mapping、captions、manifest 和 audit。SVG 文本保持可编辑，但查看端需要相同字体。

## expected_output/

这是开发时用本作品脚本真实生成的**文本部分**示意输出。按赛题“提交包只收文本”的限制，不包含 SVG/PNG；运行上述命令可在输出目录重新生成图件。`visual_audit.json` 是对当时真实图件执行的审计记录，不代表对提交包内不存在图片的再次认证。

解读口径：S05 的 score 缺失未填 0；重复 S06 删除一条并记录；S18 保留为异常候选；柱状图零基线，误差线为均值 95% t CI；显著性为真实 Holm 校正结果；Pearson 使用成对完整观测。所有数值仅用于接口演示。
