# label_plan.json

相对路径以计划文件所在目录解析。计划只使用案例给定的准确文字，不自行翻译。

## 顶层与图件

```json
{
  "case_id":"DEMO",
  "figures":[{
    "id":"figure_en",
    "source":"source/figure.svg",
    "output":"figure_en.svg",
    "language":"en",
    "font_family":"Arial",
    "neutral_node_ids":["tick_0","unit"],
    "approved_unedited":["method_note"],
    "protected_boxes":[{"id":"arrow","x":280,"y":235,"width":240,"height":60}],
    "edits":[]
  }]
}
```

language 只能是 en、zh、bilingual。每图单独声明，不额外生成未要求的语言。

- neutral_node_ids：数字、单位、纯科学符号等已核对且无需语言转换的 text ID。
- approved_unedited：已核对但不修改的其他文字 ID；必须在台账有理由。
- 其余非目标 text 若未列入两类，审计失败，防止漏看标签。
- protected_boxes：箭头、关键图形等禁止标签进入的矩形区域，坐标与 SVG viewBox 一致。

## 定点替换

```json
{
  "node_id":"title",
  "expected_text":"Protein Expresion",
  "labels":[
    {"lang":"zh-CN","text":"蛋白质表达"},
    {"lang":"en","text":"Protein expression","scale":0.85}
  ],
  "box":{"x":40,"y":30,"width":720,"height":100},
  "font_size":30,
  "min_font_size":14,
  "line_gap":6,
  "text_anchor":"start",
  "font_family":"Noto Sans SC"
}
```

expected_text 必须与源 text 的全部 itertext 完全相等。labels 是逻辑文本，不是手工删节后的短句：

- en：通常只有一项 lang=en；
- zh：通常只有一项 lang=zh-CN；
- bilingual：必须各有一项中文和英文，顺序按案例要求；
- scale 控制该语言相对字号，缺省 1；
- 可在 text 中用 `\n` 指定语义换段，编辑器仍会在 box 内自动换行。

box 是允许文字占用的安全矩形。font_size 从声明值每次下降 0.5，min_font_size 为可读下限。无法容纳时失败，不删除文字。text_anchor 为 start/middle/end。

font_path 可显式指定实际字体文件；缺省自动发现。字体 cmap 必须覆盖所有非空白字符，包括中文、希腊字母和符号。

## 输出标签结构

目标 text 保留原 ID、fill、font-weight 等未声明属性；子行使用：

```xml
<tspan x="40" y="60" font-size="24" xml:lang="zh-CN" data-lang="zh-CN">蛋白质表达</tspan>
<tspan x="40" y="92" font-size="20.4" xml:lang="en" data-lang="en">Protein expression</tspan>
```

排版产生的换行/空白在审计时按语言规则去除，再与给定逻辑文本比较。可见字符缺失或额外语言都会失败。

## label_map 与 label_check

label_map.json 保存源文本、给定逻辑标签、实际视觉行、字体文件 SHA256、适配字号和文本框。label_check.json 保存逐标签 language_pass、layout_pass、status 和失败定位，是案例标签核对结果，不代替人工视觉检查。
