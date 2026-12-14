# 定点编辑、图表数据与版本迭代

## 原则

修改已有 PPTX 时不从论文重新生成整稿。先命名快照，再按 slide + shape_name/shape_id/placeholder_idx 定位；目标必须唯一。expected_text、expected_box、expected_data 不一致时拒绝操作，避免多轮修改后误改对象。

未触及页面、非目标 shape 和母版/版式/theme 必须保持。完成后再跑证据/结构验证、逐页 diff 和真实渲染；XML 不变不能替代视觉检查。

## edit_plan.json

```json
{
  "base_plan":"deck_plan.json",
  "starting_deck":"/app/work/v1/presentation.pptx",
  "revision":{"label":"reviewer revision","reason":"local wording and chart layout"},
  "operations":[]
}
```

base_plan 提供 case_id、页级证据、页数和样式约束。没有 base_plan 时需在编辑计划内直接提供这些字段。operations 顺序执行，reorder_slides 若使用必须为最后一步。

## 操作

| type | 关键字段 | 用途与保护 |
|---|---|---|
| replace_runs | slide、target、replacements | 在单个 run 内精确替换一次，保留混合字体/上下标；推荐用于术语、数字和短句 |
| replace_shape_text | slide、target、paragraphs/new_text | 整体改写；可能重置混合格式，复杂科学记号优先 replace_runs |
| set_notes | slide、notes | 只更新 Speaker/Transition/Q&A |
| move_resize | slide、target、expected_box、x/y/w/h | 移动/缩放指定对象，先核对原几何 |
| delete_shape | slide、target | 删除明确目标；expected_text 可防止误删 |
| add_text/add_image/add_table/add_chart | slide、element | 局部新增原生对象 |
| update_chart | slide、target、expected_data、data | 核对类别和全部 series 后替换内嵌 workbook 数据 |
| reorder_slides | new_order | 全页排列的排列组合；shape 和 slide_id 保持 |

target 示例：

```json
{"shape_name":"EvidenceChart"}
{"placeholder_idx":1,"expected_text":"original full text"}
{"shape_id":7}
```

## 原生图表与何时只能引用原图

chart element：

```json
{
  "type":"chart","name":"EvidenceChart","chart_type":"column",
  "categories":["Baseline","Method"],
  "series":[{"name":"Coverage","values":[80,92]}],
  "title":"Figure 2","value_axis_title":"Coverage (%)",
  "value_axis_min":0,"value_axis_max":100,
  "x":5.6,"y":1.5,"w":6.7,"h":4.5,"ref":"Figure 2"
}
```

支持 column、bar、line。生成的是 PowerPoint 原生 chart 和内嵌 .xlsx 工作簿，不是图片；verify_deck 检查 workbook 存在及数值证据。

只有论文正文/数据表提供准确类别和值时才重绘。位图无法可靠取数、复杂统计图含误差线/多层面板、示意图或显微图像时，保留原图并标 ref/图注；不得用视觉估读冒充实测数据。轴范围、单位、百分比/百分点和误差定义必须按来源设置并查看渲染。

## 版本命令

```bash
python scripts/version_deck.py snapshot --pptx /app/output/presentation.pptx \
  --workdir /app/work/versions --label initial --note "first complete deck"
python scripts/edit_deck.py --plan /app/work/edit_plan.json \
  --outdir /app/output --workdir /app/work
python scripts/verify_edit.py --receipt /app/output/edit_receipt.json --outdir /app/output
python scripts/version_deck.py diff \
  --before /app/work/revisions/<id>/before.pptx --after /app/output/presentation.pptx \
  --out /app/output/version_diff.json
```

edit_deck 自动把 before/after 存入带 revision_id 的目录；edit_receipt 记录 SHA256、目标 slide/shape 和快照路径。change_log 记录逐项操作，version_diff 按 slide_id 对比页序、notes、shape 文本/几何/图片哈希和图表数据。

命名版本：

```bash
python scripts/version_deck.py snapshot --pptx /app/output/presentation.pptx \
  --workdir /app/work/versions --label reviewed
python scripts/version_deck.py rollback --workdir /app/work/versions \
  --version v001 --out /app/work/rollback/presentation.pptx
```

rollback 先校验快照 SHA256，复制到新位置，不删除历史，并写 rollback_log.json。回滚后仍需重新渲染和验证，才能作为交付版。

## 边界

本实现处理 .pptx，不处理 .pptm 宏。已有 SmartArt、动画、复杂图表和嵌入对象尽量原样保留，但不要对不支持的对象强行整体改写；无法定点操作时标限制。diff 是原生对象语义差异，不保证发现所有渲染变化，最终 PDF/PNG 与 visual_review 仍为必需。
