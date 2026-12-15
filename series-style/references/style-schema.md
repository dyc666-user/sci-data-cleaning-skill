# series_plan.json 与可复用配置

`make_plan.py --case --inventory --out` 生成计划草稿（图稿绝对路径、素材候选、名称匹配的映射骨架、众数字体、近似色 color_map、class 角色初值、case 文本颜色线索），Agent 按案例参考样式修订后作为执行输入。计划不包含正式答案。

## 顶层

```json
{
  "case_id":"DEMO",
  "assets":[{"asset_id":"cell","path":"assets/cell.svg","role":"cell object"}],
  "required_asset_counts":{"cell":2},
  "style":{},
  "figures":[],
  "mappings":[]
}
```

`required_asset_counts` 按案例对象/素材数量约束填写；审计按实际嵌入映射计数。若案例允许某素材不出现，不强制填写。

## figures 与科学保持

```json
{
  "id":"figure_a",
  "source":"source/figure_a.svg",
  "output":"figure_a.svg",
  "node_roles":{"stage_one":"primary","stage_two":"secondary"}
}
```

source 必须是有唯一元素 ID 的 SVG。node_roles 只指定允许改样式的节点。编译器不接受 script/foreignObject。文字、几何、ID、元素数、viewBox 和方向由审计比较。

栅格/模型草稿需先重建为真正 SVG，不能整页嵌入 PNG。素材位图可嵌入指定 image 节点，其他文本和图形仍可编辑。

## style

```json
{
  "font_family":"Arial",
  "strict_palette":true,
  "palette":{"primary":"#0072B2","secondary":"#009E73","text":"#1F2933","background":"#FFFFFF"},
  "color_map":{"#E15759":"#0072B2","#4E79A7":"#009E73"},
  "class_roles":{"title":"title","label":"label","note":"note"},
  "roles":{
    "title":{"font_size":26,"font_weight":700,"fill":"#1F2933"},
    "label":{"font_size":18,"font_weight":600,"fill":"#1F2933"},
    "primary":{"fill":"#0072B2","stroke":"#1F2933","stroke_width":2.5}
  },
  "global_stroke":{"stroke_width":2.5,"stroke_linecap":"round","stroke_linejoin":"round"}
}
```

- color_map 对属性值执行不区分大小写的旧值替换，包括 style 字符串。
- class_roles 按 SVG class 应用，node_roles 按 ID 应用；引用不存在的 role 会失败。
- font_family 显式写入所有 text/tspan，保持文本可编辑。
- global_stroke 只作用于原本已有 stroke 的元素，不给无边框对象新增轮廓。
- strict_palette=true 时，输出中出现的十六进制颜色必须在 palette、color_map 目标、roles 或 allowed_colors 中。
- 字体/字号/颜色的角色层级从实际参考提取；不要为统一而抹掉标题与注释的层级。

## 素材到阶段映射

```json
{
  "figure_id":"figure_a",
  "node_id":"asset_stage_a",
  "asset_id":"cell",
  "stage":"A. Isolate"
}
```

目标必须已存在且为 `<image>`。编译器保留其 x/y/width/height/transform，仅替换 href 为素材字节的 data URI，并同时写 xlink:href 以兼容查看器。同一 figure_id+node_id 不允许重复映射。

output/asset_map.json 保存资产相对路径、SHA256、stage 和 figure 关系；output/style_config.json 是新增/替换图继续复用的样式事实来源。

## 内容台账与生成日志

content_ledger.json 至少记录每图原始科学对象、精确文本、节点数/清单、布局方向、允许修改属性和源哈希。generation_log.json 记录每次真实模型调用的模型/工具、提示、参考图、输出、检查和限制，不写 API Key。

自动结构审计不能判断生成素材是否画对科学对象，因此 content ledger 与人工视觉检查不可省略。
