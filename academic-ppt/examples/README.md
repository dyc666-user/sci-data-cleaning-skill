# 最小合成示例（不是正式案例答案）

输入由文本脚本生成：三页合成论文、一张合成 Figure 1、一个含真实母版/版式的 PPTX 模板。研究主题、数字和结论均为测试构造，不能作为科研事实引用。

## 完整调用

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/inspect_inputs.py --input-dir examples/work --out /tmp/paper_deck_input_inventory.json
python scripts/make_deck_plan.py --case examples/input/case.json --inventory /tmp/paper_deck_input_inventory.json --out /tmp/deck_plan_draft.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir /tmp/paper_deck_output
python scripts/render_deck.py --outdir /tmp/paper_deck_output --dpi 110
python scripts/verify_deck.py --plan /tmp/paper_deck_output/deck_plan.json --outdir /tmp/paper_deck_output
python scripts/dump_deck.py /tmp/paper_deck_output/presentation.pptx
```

计划采用 create 模式和模板真实 layout，固定 6 页、6 分钟、合成 journal club。每页都有 PDF 页码和逐字 quote；结果页同时引用 Figure 1 图注和“12 percentage points”原文结果句。讲稿包含 Speaker、Transition、Q&A，并明确合成数据的外推限制。

成功运行生成：

- 6 页可编辑 presentation.pptx，含原生命题备注；
- slides.pdf 和 6 张 PNG；
- evidence_map.json、speaker_notes.md、deck_plan.json；
- manifest、render/change/run/verification 记录。

## expected_output/

保留一次真实运行的文本部分和 visual_review.json。PPTX、PDF、PNG、输入论文与模板不进入提交包，需用上述命令重建；render_log 和 verification 记录对应当时完整二进制运行，不表示对提交包内不存在的二进制重新认证。

## 自检

```bash
python scripts/selftest.py
```

13 项测试覆盖真实 PDF/模板、6 页原生对象和备注、全部引文与真实渲染、错误引文、缺备注、页数约束、起始 deck 适配、整页栅格化拒绝、成品回读、计划脚手架、占位提示残留、图片拉伸与文本溢出自动缩字号。没有 Office 渲染器时可用 `--skip-render` 做开发检查，但不能据此声称渲染通过。
