# 合成最小案例（接口演示，不是正式案例或答案）

使用 `make_example_assets.py` 生成的三页合成论文和真实 PPTX 模板，做一次 6 页的合成 journal club。材料中的主题、数字和结论均为测试构造，不能作为科研事实引用。

完整调用（一条命令）：

```bash
python examples/make_example_assets.py --outdir /tmp/ex/assets
mkdir -p /tmp/ex/input && cp /tmp/ex/assets/synthetic_paper.pdf /tmp/ex/assets/template.pptx examples/input/case.json examples/input/task.md /tmp/ex/input/
python scripts/run.py --input /tmp/ex/input --work /tmp/ex/work --output /tmp/ex/output --stage prepare
# 把 /tmp/ex/work/deck_plan_draft.json 填成 /tmp/ex/work/deck_plan.json（示例：examples/example_plan.json，6 页）
python scripts/run.py --input /tmp/ex/input --work /tmp/ex/work --output /tmp/ex/output --plan /path/to/deck_plan.json --stage finish
python scripts/dump_deck.py /tmp/ex/output/presentation.pptx
```

计划采用 create 模式与模板真实版式，固定 6 页、6 分钟。每页都有 PDF 页码和逐字 quote；结果页引用 Figure 1 图注与"12 percentage points"原文结果句。讲稿包含 Speaker、Transition、Q&A，并明确合成数据的外推限制。

成功运行生成：6 页可编辑 `presentation.pptx`（含原生备注）、`slides.pdf` 与 6 张 PNG、`evidence_map.json`、`speaker_notes.md`、`deck_plan.json`，以及 template_check / consistency / page_deviation / render / run / verification 记录。

## expected_output/

保留一次真实运行的文本部分（JSON/Markdown，含 `visual_review.json`）。PPTX、PDF、PNG、输入论文与模板不进入提交包，需用上述命令重建；`render_log.json` 与 `verification.json` 对应当次完整运行，不代表对提交包中不存在的二进制重新认证。

## 自检

```bash
python scripts/selftest.py            # 12 项正负例（含一次真实导出）
python scripts/selftest.py --skip-render
```

输出见 `selftest-output.txt` 与 `selftest_report.json`。没有 Office 渲染器时可用 `--skip-render` 做开发检查，但不能据此声称预览通过。
