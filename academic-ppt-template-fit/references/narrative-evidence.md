# 页级叙事与证据规则

## quote 的取法

quote 从 `paper_plain.md` 原样复制同一行内的连续片段（验证会忽略空白、标点与连字符，但不能跨行拼接）。页面上的每个数字都要能在本页某条 quote 中找到：表格里单独成行的数值（如 `27.94`）可以单独作为 quote，并补一条包含表名/表号的 quote（如 `Table 2 shows ...`）。图注行是结果页最可靠的 quote 来源。

## 先提取主线，再分配页数

从论文和任务书提取研究问题、本文贡献、方法、关键结果、条件和限制。不要按 PDF 段落或章节机械切块。每页设置一个 `claim`，页面标题尽量表达该主张，而非只写“Results”。

建议骨架按论文实际内容调整：标题 → 问题/缺口 → 方法 → 一组或多组关键证据 → 限制 → 结论。固定页数较少时合并支撑细节，不删关键限制；页数较多时按证据组拆结果页，不重复摘要。

受众和时长决定详略，不能改变结论强度。示意图只说明方法，不能作为实验结果；他人工作标 `prior_work`，本文补充材料标 `supplement`。

## 每页 evidence 必填

```json
{
  "source":"/input/paper.pdf",
  "page":7,
  "section":"3.2 Results",
  "ref":"Figure 2",
  "kind":"figure_data",
  "attribution":"own",
  "quote":"Figure 2. ..."
}
```

- quote 是该页原文逐字句/图注，不是 Agent 的总结；验证器按页提取文本并忽略排版空白/断行连字符后匹配。
- page 是 PDF 物理页码；section/ref 给出语义定位。若印刷页码不同，可在 section 补充。
- kind 可用 metadata/text/method/figure_data/table/equation/schematic/limitation。
- 页面出现的 Figure/Table 编号必须与 evidence.ref 一致。
- `strict_numbers=true` 时，页面可见数字/单位必须出现在本页任一 quote 中；页码来源脚注不参与检查。
- 结果页不能只有 schematic 证据。语义是否支持 claim 仍需 Agent 对照原文判断，字符串匹配不等于因果验证。

标题页用论文首页标题作 metadata 证据；过渡页也需来源，不能留空。缺失信息写“未报告”并说明查找范围，不补造。

## 讲稿与页面分工

每页 notes 包含：

- Speaker：如何解释主张、条件和证据，不简单复述 bullets；
- Transition：为什么进入下一页，末页可写结束语；
- Q&A：可能被问到的补充证据或明确未报告项。

讲稿不能引入页面和证据之外的新结果。另输出 speaker_notes.md 供检索，PPTX 原生命题备注才是放映时使用的主版本。

## 视觉复核

自动检查只覆盖文件结构、几何边界、部分字号/重叠、引文和预览存在性。必须逐页查看 PNG：文字是否溢出、项目符号是否正常、字体是否替换、图中文字是否可读、图表编号与主张是否一致、模板页脚/Logo 是否保留。将结果写 visual_review.json；未检查不能声称版式已认证。
