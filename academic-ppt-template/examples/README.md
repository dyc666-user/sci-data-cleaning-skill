# 最小合成模板适配示例（不是正式案例答案）

文本生成器创建三页合成论文、Figure 1 和真实 PPTX 模板。模板使用非默认 accent1 `1F6F78`、Arial/Microsoft YaHei theme，并把 layout 重命名为 Academic Title、Academic Content、Academic Two Content。研究内容和数字均为测试构造。

## 完整调用

```bash
python examples/make_example_assets.py --outdir examples/work
python scripts/profile_template.py --template examples/work/template.pptx --out examples/work/template_profile.json
python scripts/create_deck.py --plan examples/example_plan.json --outdir examples/work/v1
python scripts/edit_deck.py --plan examples/example_edit_plan.json --outdir examples/work/v2 --workdir examples/work/history
python scripts/verify_edit.py --receipt examples/work/v2/edit_receipt.json --outdir examples/work/v2
python scripts/version_deck.py diff --before examples/work/v1/presentation.pptx --after examples/work/v2/presentation.pptx --out examples/work/v2/version_diff.json
python scripts/render_deck.py --outdir examples/work/v2 --dpi 110
python scripts/verify_deck.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
python scripts/verify_template.py --plan examples/work/v2/deck_plan.json --outdir examples/work/v2
```

6 页通过 `layout_map` 使用语义角色，不写死版式索引。封面 Audience 进入 subtitle placeholder 1；结果 EvidenceChart 进入双内容页的 placeholder 2，并保留原生 chart/workbook。auto_fit 使用实际 Arial 字体测量，标题/正文字号下限为 24/16pt。

第二轮只修改第 2 页 run 内文字和备注。实际结果为 5 张未触及页面、18 个非目标 shape 和模板保持，version_diff 仅报告第 2 页。

## expected_output/

保存最终 v2 的 template_profile、template_check、证据、渲染、编辑和版本文本记录。PPTX、PDF、PNG、输入模板和快照不进入提交包，需用上述命令重建。

## 自检

```bash
python scripts/selftest.py
```

12 项测试覆盖自定义 theme/layout 画像、6 页角色绑定、placeholder chart、真实字体适配、对比度、整册一致性、证据与渲染、局部编辑保持，以及未知 layout、最低字号溢出、低对比度、SourceNote 不一致、图片拉伸和错误编辑预期值负例；另验证图片和表格 placeholder 继承。
