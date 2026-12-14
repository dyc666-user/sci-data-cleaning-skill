# 中英排版、科学符号与生图复核

## 文本准确性

以给定替换表为唯一文本事实来源。保留大小写、正负号、希腊字母、上下标、小数点、有效数字、单位空格和限定语。不要把 `mM` 改成 `mM` 的视觉近似字符，不要擅自把 μ 写成 u，也不要将 `ΔΨm` 重新排版为含义不同的形式。

当前编辑器以 Unicode 文本和 tspan 处理标签；复杂数学公式/上下标需在 SVG 中用独立 tspan 的 baseline-shift 等明确结构，并纳入人工检查，不能仅靠字体视觉猜测。

## 中英混排

双语层级通常为主语言较大、第二语言为 0.8–0.9 倍，但须服从案例。中文按字符换行，英文按词换行，不在单词中间折断；科学记号与单位尽量保持同段。行高默认字号 1.2 倍，语言间可另设 line_gap。

不要通过缩窄字距、无限缩小字号或删除文字解决拥挤。扩大标签框只能进入任务允许的空白区，不能移动箭头、覆盖关键图形或改变逻辑关系。

中英文字体必须有真实 cmap 覆盖；SVG 文本可编辑，查看端需安装字体。PNG 用于核对实际字形，不能只凭字体名称推断中文可用。

## 生图模型调用

需要生图时，以原图为第一参考，并一次写全：

```text
Task: edit this scientific figure into [en/zh/bilingual].
Replace only these labels: [node/object -> exact given text].
Preserve: all non-target graphics, colors, arrows, node counts, numbers, symbols and units.
Layout: keep canvas/orientation; wrap only within [safe region]; minimum font size [...].
Language: output only [requested version]; do not invent another language version.
Avoid: extra labels, watermarks, gradients, deleted qualifiers, moved graphics, new claims.
```

每次真实调用在 generation_log.json 记录工具/模型（若提供）、提示、参考图、输出、语言、标签核对、非目标检查和限制。模型输出必须看图，英文-only 要搜索是否仍有中文，双语要逐项核对两种文字。

模型拼写或 OCR 不是文本事实来源。出现错误时定向编辑；若无法保留非目标图形，使用 SVG 确定性路径或标 partial。水印和额外元素按案例要求判定，未满足时不能报成功。

公开参考：K-Dense-AI generate-image Skill 的参考图编辑、完整提示、生成后看图及“不信任模型文字”原则（MIT），https://github.com/K-Dense-AI/claude-scientific-writer/tree/main/skills/generate-image 。本作品的字体测量、语言审计和非目标 XML 保持按本题独立实现。
