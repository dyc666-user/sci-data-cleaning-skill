# 对照实验：基础做法 vs 本 Skill（作者侧，非平台正式案例）

平台用固定的 3 个案例比较基础 Agent 与加载本 Skill 的 Agent；本页是作者侧可复跑的对照，材料为公开论文（arXiv 1512.03385 ResNet）和作者自建模板，不代表平台测评结果。

## 方法

- 基础做法 A（`baseline_deck.py --mode default-template`）：忽略模板，用 python-pptx 默认主题，把论文文本按句切分填入 10 页。
- 基础做法 B（`--mode template-basic`）：使用模板，但每页粘贴一段正文，无原图、无证据映射、无备注、无检查。
- 本 Skill：`run.py --stage prepare` → 计划 → `--stage finish`（10 页，中文，6 页含论文原图）。
- 指标由 `compare_runs.py` 从产物文件计算（不读自述），模板哈希对照 `template_a.pptx`。

复跑：

```bash
python scripts/baseline_deck.py --input-dir cases/resnet_create/input --output /tmp/baseline_default --mode default-template
python scripts/baseline_deck.py --input-dir cases/resnet_create/input --output /tmp/baseline_basic --mode template-basic
python scripts/render_deck.py --outdir /tmp/baseline_default && python scripts/render_deck.py --outdir /tmp/baseline_basic
python scripts/compare_runs.py --skill cases/resnet_create/output --baseline /tmp/baseline_default --template cases/resnet_create/input/template_a.pptx --md comparison.md
```

## 结果（2026-12-16，本机，PowerPoint 导出）

| 指标 | 本 Skill | 基础 A（默认主题） | 基础 B（模板+粘贴） |
|---|---|---|---|
| 母版/版式/theme 与模板字节一致 | 是 | 否（未用模板） | 是 |
| 使用命名版式的页面 | 10/10 | 10/10（默认版式） | 10/10 |
| 占位提示残留 | 0 | 0 | 0 |
| 最小字号 | 9pt（来源注释） | 14pt | 14pt |
| 估算文字溢出框数 | 1 | 9 | 9 |
| 论文原图页数 / 拉伸 | 6 / 0 | 0 / 0 | 0 / 0 |
| 有来源定位的页面 | 10/10 | 0/10 | 0/10 |
| 有讲稿备注的页面 | 10/10 | 0/10 | 0/10 |
| 页码 | 9/9 | 0/9 | 0/9 |
| 真实导出 PDF+PNG | 是 | 是 | 是 |
| 流程脚本耗时 | 约 22 秒（prepare+finish，不含模型写作） | — | — |

## 解读与边界

- 增益主要来自三处：真实模板继承可证明（哈希一致）、页级证据与备注全覆盖、原图按编号进入结果页；两种基础做法的 9 个溢出框来自整段粘贴。
- 字号 9pt 仅用于页脚来源注释（阶梯规定正文下限 12pt）；本 Skill 仍有 1 个估算溢出框（图注），由逐页视觉复核处理。
- 该对照只说明本 Skill 在作者侧材料上的行为，不证明平台 3 个案例的增益；平台的白板与重复运行由组织方提供。
- 本 Skill 的成本：需要模型写一份页级计划（约 3–5 次请求）；基础做法不需要。
