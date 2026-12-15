# Harbor 运行时契约与交付

## 输入与预算

事实来源为 `/input/case.json`、`/input/task.md`、实际图稿/素材/参考图和 `environment/resources.yaml`。Skill 挂载 `/skills/weekly-skill`，输入只读，中间文件 `/app/work`，最终结果 `/app/output`。

预算 64 次模型请求、900 秒、16384 tokens/响应。先锁定内容和样式，再批量处理；保留早期可用 SVG 和配置。模型重试最多两轮同类修正，避免耗尽预算。

## 每案例交付

- output_contract 要求的全部图稿：真实可编辑 SVG 与对应 PNG 预览；
- style_config.json、asset_map.json、content_ledger.json；
- input inventory、manifest、series audit、render/run/generation logs；
- result.json：case_id 和全部原契约字段，真实状态、来源和限制。

PNG 必须从交付 SVG 实际渲染。渲染链为 CairoSVG → rsvg-convert → 无头浏览器 → 内置回退光栅化器（scripts/svg_raster.py，纯标准库近似渲染：无抗锯齿/渐变/裁剪，位图字形文字）；每步在 render_log.json 记录渲染器与局限。所有脚本零第三方硬依赖（Pillow 也不需要）。SVG 中不得只有整页栅格图；文字和可编辑图形保持矢量。素材位图可按指定 image 节点嵌入。

## 提交包限制

最多 50 个 UTF-8 文本文件，单文件 500KB，总计 2MB，无符号链接。允许 .md/.txt/.json/.py/.svg 等文本；提交包含 png、pdf、docx、pptx 等即不合法。运行时图像二进制不受此限。

根目录需 SKILL.md、SUBMISSION.md、GITHUB_URL.txt。示例只能使用合成/公开材料并明确标注，不交正式案例结果、白板或预测成绩，不含任何凭据。

result.json 优先用 `build_result.py --case /input/case.json --auto --outdir /app/output --out /app/output/result.json` 预填（figures、配置路径、status 来自 manifest 与审计），再用 --values 补案例特有字段；契约字段缺失时脚本退出 2 并列出缺项。

## 状态判定

success 要求全部必需图、配置、预览和契约字段完成且经过检查。缺素材、SVG 不可编辑、节点/科学内容未保持、PNG 未渲染或模型水印/额外元素不满足要求时，按影响范围 partial/failed，不用自动审计替代人工视觉复核。
