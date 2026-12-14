# 模板画像、占位符映射与整册格式适配

## 1. 先画像，不猜模板

```bash
python scripts/profile_template.py --template /input/template.pptx --out /app/work/template_profile.json
```

template_profile.json 记录源 SHA256、画布、master 数量和关系、每个 layout 的 part/name/index、placeholder idx/type/几何、role_candidates、主题色和 major/minor 中英文字体。已有页面 layout 使用统计用于发现“只修前几页”的遗漏。

layout 名称和索引只来自实际文件。语义角色由 Agent 按页内容映射：

```json
"layout_map": {
  "title": "Academic Title",
  "content": "Academic Content",
  "two_content": "Academic Two Content"
}
```

页面写 `layout_role`，create_deck 解析为真实 layout。映射不存在或名称不匹配即失败，不回退默认 Office 模板。

## 2. 内容进入正确槽位

标题和 body 优先使用 title/body/OBJECT placeholder。额外 element 可指定：

```json
{"type":"text","name":"Audience","placeholder_idx":1,"text":"..."}
{"type":"chart","name":"EvidenceChart","placeholder_idx":2,"categories":["A"],"series":[{"name":"Score","values":[92]}]}
{"type":"image","name":"Figure2","placeholder_idx":1,"path":"fig2.png","fit":"crop"}
{"type":"table","name":"Table1","placeholder_idx":1,"rows":[["A","B"]]}
```

部分 OBJECT placeholder 在 python-pptx 中没有 insert_chart/table/picture 方法。本实现此时在 placeholder 几何内创建原生对象，把原 `p:ph` 定义复制到新对象并移除空占位符；verify_template 必须重新确认 idx、名称和 is_placeholder，不能把普通悬浮对象算作继承。

没有合适槽位时才在版心内添加原生对象，并记录原因。不能覆盖模板页脚、Logo 或装饰区。

## 3. 字体测量与字号阶梯

style 示例：

```json
{
  "font_family":"Arial",
  "title_font_size":28,
  "body_font_size":19,
  "min_title_font_size":24,
  "min_body_font_size":16,
  "auto_fit":true,
  "title_color":"17365D",
  "body_color":"1F2937",
  "background_color":"FFFFFF"
}
```

text_layout.py 通过 matplotlib font discovery 找实际字体文件，Pillow 测量词宽/中文字符、行数和段落高度。auto_fit 每次下降 0.5pt，保留相对层级；达到角色最小字号仍放不下即失败。font_file 可显式指定，找不到字体时不静默回退。

长标题优先改成更准确的单页短主张或调整页结构，不靠微字硬塞。测量是版面预警，最终仍需查看 PowerPoint/LibreOffice 渲染。

## 4. 主题色、对比度和中英文字体

主题 XML 和母版/版式关系保持不变，不能用每页硬编码色块覆盖模板。标题/正文颜色需与声明背景达到对比度：标题（大字）至少 3.0:1，正文至少 4.5:1。复杂背景上的文字必须人工检查，自动白色背景计算不够。

中文需要真实字体覆盖；跨机导出时记录模板 theme 字体、实际字体文件和替换。缺字、回退或字宽变化导致溢出时标 partial 并重新排版。

## 5. 图片与图表容器

- 普通 image 默认 contain，按原宽高比居中，不拉伸。
- placeholder 图片可采用受控 crop，必须在 element 写 `fit:"crop"`；未声明裁剪会被拒绝。
- 无 crop 时比较源图片和 shape 宽高比，偏差超过 2% 失败。
- crop 可能切掉坐标轴、图例或误差线，必须看渲染；关键内容被裁时改 contain 或换 layout。
- 原生 chart 在 placeholder 内保留 chart/workbook，轴范围、单位和图例可读性按论文设置。

## 6. 批量一致性与适配审计

```bash
python scripts/verify_template.py --plan /app/output/deck_plan.json --outdir /app/output
```

template_check.json 检查：

1. 原模板 master/layout/theme 及关系未改；
2. 每页 layout_role 对应实际 layout part；
3. 每个声明 placeholder 绑定仍存在且继承未丢失；
4. 实际字体测量、角色最小字号和颜色对比度；
5. 图片比例与受控 crop；
6. 同一 layout 的标题几何一致，SourceNote 跨页位置/尺寸一致；
7. 例外只在计划明确声明时接受。

批量一致不是机械相同：标题页、章节页可有自己的 layout；按 layout 分组检查。需要标题位置变化时在 allow_title_geometry_variation 中列出版式并说明。

完整流程还需 verify_deck、真实 PDF/PNG、visual_review 和编辑任务的 version_diff。template_check 通过只说明结构/规则符合，不认证科学内容或所有渲染细节。
