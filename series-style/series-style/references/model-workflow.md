# 生图模型调用与复核

## 参考图选择

编辑已有图时，reference_images 的顺序和职责必须明确：当前原图、已确认风格参考、该图指定素材。新增图使用同系列已确认图和所需素材。不要把不相关图、不同风格草稿或错误素材同时送入，避免模型混淆来源。

涉及未公开、患者、受限或 embargo 材料时，遵守任务授权和工具数据政策；不能因风格统一擅自外发。

## 完整提示模板

一次写全，不用“美化一下”这类模糊提示：

```text
Task: Create/edit one scientific series figure using the attached references.
Scientific content to preserve: [exact objects, labels, node count, connections].
Asset mapping: [asset id/file -> exact figure/stage, required count].
Layout: [wide/portrait/square], [left-to-right/top-to-bottom], preserve positions and orientation.
Style: [font], [exact role colors], [stroke widths], [flat/gradient], [lighting/view].
Render exactly this text: "..."; do not invent other labels.
Keep: [scientific regions, geometry, object identity].
Change only: [font/colors/strokes/specified asset].
Avoid: extra nodes, changed object counts, 3D, shadows, gradients, watermarks, new claims.
```

编辑模式同时说明“改什么”和“保留什么”。生成素材时优先单对象、无文字、指定背景和统一视角。文字由 SVG 文本层最终保证，不信任模型拼写。

## 调用记录

每次真实调用在 generation_log.json 写入：

```json
{
  "call_id":"asset_cell_v1",
  "tool":"available image generation tool",
  "model":"actual model identifier if exposed",
  "prompt_path":"prompts/asset_cell_v1.txt",
  "reference_images":["assets/reference.png"],
  "output":"assets/cell_v1.png",
  "status":"generated",
  "visual_check":{"object_identity":"pass","text":"not_applicable","extra_elements":"fail"},
  "limitations":["watermark remains"]
}
```

没有执行的调用不得写 generated；失败保存真实错误。不要在日志或提示中写 Token、API Key、账号或密码。

## 两轮复核与回退

每次生成后实际看图：科学对象身份、数量、素材对应、精确文字、节点/拓扑、布局方向、字体/颜色/描边、裁切、额外元素和水印。第一次不合格可做定向编辑；同类问题第二轮仍失败时停止重复，用确定性 SVG 编译/重建或标 partial。

模型结果不是科学证据。显微、凝胶、仪器输出和定量图不能用生成图替换。概念素材若用于论文，另核对目标场所的生成式 AI 披露政策。

## 公开参考

- 提示结构、参考图编辑、生成后必须看图及“不信任模型文字”的原则参考 K-Dense-AI claude-scientific-writer 的 generate-image Skill（MIT）：https://github.com/K-Dense-AI/claude-scientific-writer/tree/main/skills/generate-image 。
- 样式作为可复用“主题/令牌”（色板 + 字体配对的显式表）并应用到系列内每个图稿的做法，借鉴 anthropics/skills 的 theme-factory 与 brand-guidelines Skill（MIT）：https://github.com/anthropics/skills/tree/main/skills/theme-factory 、https://github.com/anthropics/skills/tree/main/skills/brand-guidelines 。本 Skill 的 style_config.json 即此类令牌表，并额外约束科学内容不可变。

本题代码和 SVG 保持/审计流程按实际 Harbor 契约独立实现，不依赖任何外部 API 或凭据。
