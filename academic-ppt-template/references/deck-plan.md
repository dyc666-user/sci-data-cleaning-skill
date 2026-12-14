# deck_plan.json 与真实模板/起始 deck

相对路径以计划文件目录解析。`create_deck.py` 输出的 `deck_plan.json` 会保存解析后的绝对路径，供验证和复跑。

## create：按实际模板新建

```json
{
  "case_id":"CASE",
  "mode":"create",
  "template":"/input/template.pptx",
  "audience":"domain researchers",
  "duration_minutes":12,
  "slide_count":{"exact":8},
  "strict_numbers":true,
  "style":{"font_family":"Arial","title_font_size":28,"body_font_size":18,"min_font_size":12},
  "slides":[]
}
```

slide_count 可用 exact 或 min/max。`layout` 使用 inspect_inputs.py 返回的真实版式名称或索引，不假定 Office 默认模板，也不硬编码 slideLayout7。模板适配任务优先使用顶层 `layout_map` 和每页 `layout_role`，例如 `{"layout_map":{"content":"Academic Content"}}`、`"layout_role":"content"`；实际映射由 profile_template.py 和 verify_template.py 核验。构建器删除的是输出副本中的模板示例页，母版、版式和 theme 保留。

## adapt：原位适配起始 deck

```json
{
  "mode":"adapt",
  "starting_deck":"/input/starting.pptx",
  "slides":[]
}
```

slides 数量必须等于起始 deck 页数，每项对应同序号页面。只更新出现的 title、body、elements 和 notes 字段；未声明的现有 shape 保留。已有 SourceNote 会更新而非重复添加。不得为了套模板而重建整页截图。

## 页面字段

```json
{
  "id":"result_main",
  "kind":"results",
  "layout":"Title Only",
  "title":"Figure 2 shows ...",
  "claim":"One sentence scientific claim",
  "body":[{"text":"editable bullet","level":0}],
  "elements":[],
  "evidence":[],
  "notes":{"speaker":"...","transition":"...","qa":"..."},
  "show_source_note":true
}
```

create 模式按 layout 添加页面，优先填实际 title/body placeholder；没有 body placeholder 时才增加原生文本框。adapt 模式沿用现有 layout。

## elements

坐标单位为英寸，以幻灯片左上角为原点，x/y/w/h 必须在画布内。text/image/table/chart 均可用 `placeholder_idx` 代替坐标，进入真实模板槽位；映射和继承检查见 references/template-adaptation.md。

文本框：

```json
{"type":"text","name":"Callout","x":0.7,"y":1.4,"w":4.5,"h":1.5,
 "paragraphs":[{"text":"Main result","font_size":24,"bold":true,"color":"1F6F78"}],
 "alt_text":"result supported by Figure 2"}
```

论文原图：

```json
{"type":"image","name":"Figure2","path":"/app/work/fig2.png",
 "x":5.4,"y":1.3,"w":7.0,"h":4.8,"ref":"Figure 2","alt_text":"..."}
```

图片按原宽高比 contain，不拉伸。原论文图可以是栅格，但整页截图或覆盖 90% 以上画布的图片会验证失败；标题、主张、图注和讲稿必须保持原生可编辑。

原生表格：

```json
{"type":"table","name":"EvidenceTable","x":0.7,"y":1.5,"w":11.8,"h":3.5,
 "font_size":13,"rows":[["Method","Score"],["A","91.2"]]}
```

表格数值同样受 evidence/strict_numbers 检查。复杂公式可用图片，但需在 alt_text/notes 保留源公式和定位，并将不可编辑公式列为限制。

原生数据图表：

```json
{"type":"chart","name":"EvidenceChart","chart_type":"column",
 "categories":["A","B"],"series":[{"name":"Score","values":[80,92]}],
 "title":"Figure 2","value_axis_title":"Score (%)","value_axis_min":0,"value_axis_max":100,
 "x":5.4,"y":1.5,"w":6.8,"h":4.5,"ref":"Figure 2"}
```

支持 column/bar/line，生成原生 chart 和可编辑内嵌 workbook。数据必须来自正文/数据表并纳入 evidence；位图估读不能冒充实测值。图表更新、版本 diff 和回退见 references/editing-versioning.md。

allow_overlap 可声明模板中有意重叠的 shape 名称对，例如 `[["Title","AccentRule"]]`；不得用它掩盖正文/图表遮挡。
