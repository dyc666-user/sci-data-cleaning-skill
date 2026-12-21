# deck_plan.json — 页级计划格式

相对路径以计划文件所在目录解析；`create_deck.py` 写到输出的 `deck_plan.json` 会保存解析后的绝对路径，供验证与复跑。

## 顶层字段

```json
{
  "case_id": "CASE-ID",
  "mode": "create | adapt | migrate",
  "template": "/input/template.pptx",          // create / migrate
  "starting_deck": "/input/starting_deck.pptx", // adapt（migrate 时作为 content_source.starting_deck）
  "slide_count": {"exact": 10},                 // 或 {"min": 8, "max": 12}
  "language": "zh | en",
  "strict_numbers": true,
  "style": {
    "font_family": "Arial", "title_font_family": "Georgia",
    "font_family_ea": "Microsoft YaHei", "title_font_family_ea": "Microsoft YaHei",
    "title_font_size": 30, "body_font_size": 18, "caption_font_size": 12,
    "min_font_size": 12, "source_font_size": 9, "body_space_after": 8, "line_spacing": 1.1,
    "accent_color": "1F6F78", "title_color": "1F2937", "body_color": "1F2937", "source_color": "595959",
    "add_slide_numbers": true
  },
  "slides": [ ... ]
}
```

`style` 由 `make_deck_plan.py` 从模板主题与字体环境生成：主题字体未安装时替换为已安装字体并写入 `notes`；`min_font_size` 是自动缩字号的下限，也是验证失败的阈值。

## 页面字段

```json
{
  "id": "results_main",
  "kind": "title | outline | background | method | results | discussion | conclusion",
  "layout": "Title and Content",          // 盘点中的真实版式名或索引；不存在时回退到内容版式并记录 LAYOUT_MISSING
  "claim": "一句话科学主张",
  "title": "标题即主张",
  "body": [{"text": "可编辑要点", "level": 0}, {"text": "次级要点", "level": 1}],
  "body_box": {"x": 0.5, "y": 1.6, "w": 5.4, "h": 5.0},   // 可选：图文分栏时缩小正文占位符（仍保留占位符继承）
  "elements": [ ... ],                    // 文本框 / 图片 / 表格
  "evidence": [ ... ],
  "notes": {"speaker": "...", "transition": "...", "qa": "..."},
  "show_source_note": true                // 页脚来源注释（默认 true）
}
```

adapt 模式：`slides` 数量必须等于起始 deck 页数，每项按序号对应现有页；每页仍需 `kind`、`evidence`（来源定位）与 `notes`，只更新出现的 `title`、`body`、`elements`，其余 shape 保持原样。`kind: "title"` 使 `body` 写入副标题占位符；新增图片/表格放入脚手架的 `free_box`，未声明 `body_box` 时构建器会把正文占位符收窄到新增元素左侧 0.25in（`issues.json: BODY_BOX_AUTO`，仅当新增元素距正文左缘 > 2in）。脚手架的 `existing`、`free_box` 为说明性字段，构建时忽略。

## evidence

```json
{"source": "/input/paper.pdf", "page": 4, "section": "3.2 Results", "ref": "Figure 3",
 "kind": "figure_data | text | method | limitation | metadata | schematic", "attribution": "own | prior_work | supplement | metadata",
 "quote": "逐字引文，页面上的数字与图号必须出现在其中"}
```

标题页也要有来源（`kind: metadata`，quote 为论文标题或作者行）。示意图（schematic）不能作为结果页唯一证据。

## elements（坐标为英寸，原点在左上角）

论文原图（等比 contain，不拉伸；`caption` 可选，自动生成图注文本框）：

```json
{"type": "image", "name": "Figure3", "path": "/app/work/figures/paper/fig_p4_1.png",
 "x": 6.2, "y": 1.6, "w": 6.6, "h": 4.6, "ref": "Figure 3", "alt_text": "图的内容描述",
 "caption": "Figure 3. Original caption (p. 4)", "caption_height": 0.4}
```

`placeholder: "pic"` 时优先填入版式自带的图片占位符（保持版式位置）。

文本框 / 图注 / 表格：

```json
{"type": "text", "name": "Callout", "x": 0.6, "y": 1.6, "w": 5.0, "h": 1.2,
 "paragraphs": [{"text": "12 percentage points", "font_size": 28, "bold": true, "color": "1F6F78"}], "alt_text": "..."}
{"type": "table", "name": "EvidenceTable", "x": 0.6, "y": 1.6, "w": 12.1, "h": 3.2, "font_size": 13,
 "rows": [["Method", "Top-1 error"], ["baseline", "28.2%"]]}
```

表格数值同样受 evidence/strict_numbers 检查。复杂公式可用图片，但须在 alt_text/notes 保留源公式与定位，并在 limitations 中声明不可逐字符编辑。

`allow_overlap` 可声明模板中有意重叠的 shape 名称对（如 `[["Title", "AccentRule"]]`），不得用于掩盖正文与图表遮挡。整页截图或覆盖 90% 以上画布的图片验证失败。
