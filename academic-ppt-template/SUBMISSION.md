# 提交说明：academic-ppt-template —— 可核验的模板继承与整册格式适配

## 好任务

“论文+模板→PPT”常见的表面成功并没有真实继承母版：内容被放进默认文本框，占位符关系丢失，封面修好后内页仍残留旧格式。长标题靠微字硬塞，图片被拉伸或裁掉坐标轴，导出后字体替换和跨页不一致才暴露。问题同时涉及论文证据、模板结构和批量排版，必须能逐页定位和复跑。

本作品面向指定学术模板生成、已有 deck 适配和整册格式统一。正式案例、模板和对照由平台提供。

## 好作品

1. `profile_template.py` 记录真实 master/layout part、placeholder idx/type/几何、主题字体/颜色和源 SHA256。
2. 页级计划用 `layout_map + layout_role` 把研究问题、方法、结果、限制映射到实际版式；text/image/table/chart 可绑定 placeholder_idx。
3. `create_deck.py` 保留母版/版式/theme。对缺少高级 insert 方法的 OBJECT placeholder，在其几何内创建原生对象并复制 `p:ph` 继承；后续审计确认，不把普通悬浮对象算作继承。
4. `text_layout.py` 使用实际字体文件和 Pillow 测量行数/高度，auto_fit 每次下降 0.5pt；标题/正文达到 24/16pt 等声明下限仍溢出即失败，不无限缩字。
5. `verify_template.py` 检查每页 layout/slot 继承、角色最小字号、颜色对比度、图片比例与显式 crop，以及同 layout 标题和 SourceNote 的整册一致性。
6. 既有证据/备注/chart workbook 验证、局部编辑、before/after、逐页 diff、版本回退和真实 Office 渲染继续保留；最终当前版逐页视觉复核。

公开参考 pptx-from-layouts-skill 的模板画像/语义映射、EasySlides 原生 DrawingML 和 ppt-master 未触及页面保持原则；代码以 python-pptx 独立实现。

## 好效果

不声称正式案例、对照增益或平台成绩。真实合成验证如下：

- **12 项集成/负例测试全部通过**，本机完整运行约 34 秒。
- 示例模板具有非默认 accent1 `1F6F78`、Arial/Microsoft YaHei theme 和自定义 Academic Title/Content/Two Content layout。
- 6 页均绑定预期 layout；封面副标题和结果图表共 **2 个显式 placeholder 绑定**通过，chart 保留内嵌 workbook。
- 所有文本真实字体测量通过，标题/正文最小字号、对比度、图片比例、标题/SourceNote 批量一致性通过。
- 页级 PDF 引文、数字、Figure 1、原生备注和 chart workbook 通过；PowerPoint COM 实际导出 PDF 和 **6 张 1467×825 PNG**。
- 第二轮局部修改仅第 2 页变化，**5 张未触及页面、18 个非目标 shape 和模板保持**。
- 图片和表格 placeholder 继承另行实测通过。
- 负例真实识别：未知 layout、最低字号仍溢出、低对比度、SourceNote 跨页不一致、图片拉伸和错误 expected_text。
- 已逐页查看最终渲染：封面、单行标题、双内容结果页、0–100% 图表和来源脚注未见溢出、拉伸或遮挡。

这些结果只证明合成模板适配和可靠性，不等同于正式科研内容质量或平台对照提升。
