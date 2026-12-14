# 最小系列图示例（合成 SVG，非正式案例）

本例两张流程图和一个细胞图标均为人工构造，不含实验数据。原图故意使用不同字体、字号、配色和线宽，用于验证素材复用与风格统一，不代表平台正式案例或成绩。

## 输入与调用

- `input/fig_a.svg`、`input/fig_b.svg`：各 10 个元素，横向两阶段布局。
- `input/cell.svg`：同一个合成细胞素材，应分别嵌入两图的 `asset_a` 节点。
- `example_plan.json`：统一 Arial、角色色、字号、线宽和素材阶段映射，要求 cell 使用 2 次。
- `content_ledger.json`：真实源哈希、文字、节点数和允许修改范围。
- `generation_log.json`：开发时两次真实生图烟雾测试及未解决的水印限制，不是核心 SVG 示例的生成记录。

从 Skill 根目录：

```bash
python scripts/selftest.py
python scripts/inspect_series.py --input-dir examples/input --out /tmp/series_inventory.json
python scripts/compile_series.py --plan examples/example_plan.json --outdir /tmp/series_output
python scripts/render_preview.py --outdir /tmp/series_output --scale 2
python scripts/audit_series.py --plan examples/example_plan.json --outdir /tmp/series_output
```

完整运行生成 2 张可编辑 SVG、2 张 1280×720 PNG、嵌入同一 SHA256 的细胞素材，以及 style config、asset map、manifest 和审计。

## expected_output/

这是开发时由本作品真实生成的**文本部分**示意输出。按本题规则，SVG 是允许的文本交付，因此保留两张成品 SVG；PNG 不允许进入提交包，故仅保留其真实尺寸、渲染器和 SHA256 记录。`series_audit.json` 对应当时完整 SVG+PNG 运行，不表示对提交包中未包含的 PNG 再次认证。运行上述命令可重新生成全部产物。

生图烟雾测试的 `model_smoke.png` 和 `model_smoke_refined.png` 只留在工作副本，不进入提交包；第二次编辑仍有水印带，未记为完全通过。
