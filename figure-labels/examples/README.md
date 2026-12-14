# 最小文字修正与中英双语示例（合成图，非正式案例）

原图、错误文字和中英对照均为人工构造，不含实验数据。给定替换表用于测试接口，不表示 Skill 自行翻译科学术语。

## 输入与修正

- `input/figure.svg`：标题含 `Protein Expresion`，细胞核标签含 `Nuclues`，另有长标签 `Membrane potential`。
- `example_plan.json`：只修改上述 3 个 text 节点，输出 bilingual；数字 `0`、`100` 和单位 `ΔΨm (mV)` 标记为已核对 neutral。
- `generation_log.json`：开发时一次真实英文-only 生图烟雾测试及水印限制，不是核心 SVG 示例的生成记录。

给定双语内容包括“蛋白质表达与线粒体功能 / Protein expression and mitochondrial function”“细胞核 / Cell nucleus”“线粒体膜电位 / Mitochondrial membrane potential”。长英文在绿色面板内按词换行，不删字。

## 调用

```bash
python scripts/selftest.py
python scripts/inspect_labels.py --input-dir examples/input --out /tmp/label_inventory.json
python scripts/edit_labels.py --plan examples/example_plan.json --outdir /tmp/label_output
python scripts/render_preview.py --outdir /tmp/label_output --scale 2
python scripts/audit_labels.py --plan examples/example_plan.json --outdir /tmp/label_output
```

完整运行生成 1 张可编辑双语 SVG 和 1 张 1600×1000 PNG，保留非目标箭头、图标、数字、符号与单位，并输出逐标签 label_check。

## expected_output/

这是开发时真实生成的**文本部分**示意输出。SVG 按本题规定保留；PNG 不进入提交包，仅保留实际渲染器、尺寸和 SHA256 记录。`label_check.json` 对应当时完整 SVG+PNG 运行，不表示对提交包中未包含的 PNG 再次认证。

`model_smoke_en.png` 仅留工作副本。生图结果的三处英文和中文移除均正确，但工具加入额外水印带，因此未记为完全合规。
