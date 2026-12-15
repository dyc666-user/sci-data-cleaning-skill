# 最小合成生成—编辑示例（不是正式案例答案）

文本生成器创建三页合成论文、一张合成 Figure 1 和真实 PPTX 模板。研究主题、数字与结论均为测试构造，不能作为科研事实引用。

## 两轮完整调用

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/inspect_inputs.py --input-dir examples/work --out /tmp/inventory.json
python scripts/make_deck_plan.py --case examples/input/case.json --inventory /tmp/inventory.json --out /tmp/deck_plan_draft.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir examples/work/v1
python scripts/version_deck.py snapshot --pptx examples/work/v1/presentation.pptx --workdir examples/work/versions --label initial
python scripts/edit_deck.py --plan examples/example_edit_plan.json --outdir examples/work/v2 --workdir examples/work/history
python scripts/verify_edit.py --receipt examples/work/v2/edit_receipt.json --outdir examples/work/v2
python scripts/version_deck.py diff --before examples/work/v1/presentation.pptx --after examples/work/v2/presentation.pptx --out examples/work/v2/version_diff.json
python scripts/render_deck.py --outdir examples/work/v2 --dpi 110
python scripts/verify_deck.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
python scripts/dump_deck.py examples/work/v2/presentation.pptx
```

第一轮按真实 layout 生成 6 页 PPTX。结果页不是位图，而是 PowerPoint 原生 chart 和内嵌 workbook，数据 80/92 来自合成论文 Figure 1，纵轴固定 0–100%。每页都有 PDF 页码、逐字 quote 和 Speaker/Transition/Q&A。

第二轮执行 3 个受保护操作：

- 第 2 页 run 内将 `targets evidence coverage` 改为 `focuses on evidence coverage`；
- 第 2 页更新讲解备注与过渡；
- 第 4 页按 expected_box 移动/缩放 EvidenceChart。

edit_deck 自动保存 before/after。实际验证中 18 个非目标 shape 和 4 张未触及页面保持，version_diff 只报告第 2、4 页，母版未变。

## expected_output/

保存最终 v2 的文本记录、edit_receipt、edit_verification、version_diff 和 visual_review。PPTX、PDF、PNG、快照、输入论文与模板不进入提交包，需用上述命令重建。日志对应当时完整二进制运行，不表示对未提交二进制重新认证。

## 自检与回退

```bash
python scripts/selftest.py
python scripts/version_deck.py snapshot --pptx examples/work/v2/presentation.pptx --workdir examples/work/versions --label revised
python scripts/version_deck.py rollback --workdir examples/work/versions --version v001 --out /tmp/ppt_rollback/presentation.pptx
```

16 项测试覆盖真实渲染、原生 chart/workbook、证据与备注、局部编辑非目标保持、错误预期文本/几何/图表数据拒绝、图表更新、逐页 diff、版本回退、页数与整页栅格化负例、成品回读、计划脚手架、占位提示残留、图片拉伸与文本溢出自动缩字号。`--skip-render` 仅供开发，不表示预览通过。
