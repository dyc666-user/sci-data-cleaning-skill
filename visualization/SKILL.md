---
name: research-visualization
description: 将科研 CSV/TSV/JSON 或 SQLite 数据制作成可复核、可编辑、可发表起点级的图件，支持散点、折线、柱状、箱线、直方图、相关热图与多面板；保留源哈希、缺失/去重口径、逐面板 plot data、视觉编码映射、误差/显著性证据、独立图注和替代文本，导出可编辑 SVG 与真实 300dpi+ PNG 并审计尺寸、字体、配色和基线。适用于科研数据可视化、figure/plot、图表选型、误差线、显著性标记、SVG/PNG 导出及 /input/case.json + task.md 固定案例。不用于论文/PPT 写作、图像后期美化、统计方法创新或声称自动通过期刊/无障碍合规。
---

# 科研数据可视化（数据一致 · 可编辑 · 真实预览）

## 适用边界

适用于从实际表格或 SQLite 生成图件，并交付绘图代码、源数据口径、逐面板数据、图注、替代文本和导出审计。固定案例可能来自 UCI Concrete、Iris（bezdek 变体）或 Wine，但不得根据名称猜字段、图型或结果。

不生成论文或 PPT，不做装饰性 3D、图像美化或统计方法创新。显微图像比例尺、复杂地图、交互网页等超出当前引擎时，交付已完成表格图并明确 partial，不伪造能力。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测中 `/skills/weekly-skill`）。依赖见 `requirements.txt`；评测使用平台 scientific-python，已满足时不联网安装。

### 0. 读取实际任务与输出契约

读取 `/input/task.md`、`/input/case.json`、数据字典、字段单位、统计结果和目标尺寸/格式。先运行：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
```

记录 `case_id`、output_contract、图件数量、变量语义、误差定义和统计证据。未指定期刊时采用通用出版起点，不写“符合某期刊”；指定了期刊才核对其官方实时要求。

### 1. 只读输入画像

```bash
python $SKILL/scripts/inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
```

检查实际 CSV 编码、字段类型、缺失/哨兵、重复、IQR 异常候选，以及 SQLite 表/schema/行数。SQLite 仅允许单条 SELECT/WITH，只读打开；保存实际 SQL。真值 0 不等于缺失，异常候选不自动删除。

### 2. 按结构与目的选图

| 数据结构/目的 | 优先图型 | 避免 |
|---|---|---|
| 两个连续变量的关联 | 散点；分组时颜色+点形 | 仅给相关系数、用双轴制造关联 |
| 有序时间/连续横轴趋势 | 折线；缺失保留断点 | 无序类别连线、跨缺失插值 |
| 无序类别分布比较 | 箱线+全部原始点，标 n | 只画均值、饼图、装饰 3D |
| 类别汇总量 | 柱状，零基线；原始点优先 | 截断长度基线、隐藏离散程度 |
| 单变量/分组分布 | 固定边界的直方图 | 未记录 bins、过多叠加类别 |
| 多变量相关结构 | 相关热图，固定 [-1,1]，数值冗余 | 仅用颜色、不说明相关方法 |

类别超过 8 个时脚本拒绝硬塞颜色；应分面、按任务聚合或选择其他编码。不要用半径表示数值、不要用双轴夸大一致趋势。

### 3. 编写 visualization_plan.json

按 `references/plan-schema.md` 写 source、缺失/去重、单位、每个 figure/panel、样式和导出。误差线只能是 `sd`、`se`、`ci95` 或 `none`，图注自动生成其含义。显著性括号必须给真实 p、方法、label 和 evidence 文件位置，禁止手填无依据星号。

默认导出 SVG + 300dpi PNG，89mm 单面板宽、8pt 字号、白底。SVG 文本保持可编辑（`svg.fonttype=none`），但字体不嵌入，跨机器外观依赖字体安装；PNG 是固定外观预览。需要 PDF/TIFF 时在 formats 显式加入。不要使用 `bbox_inches=tight` 改变声明物理尺寸。

### 4. 执行绘图

```bash
python $SKILL/scripts/visualize.py --plan /app/work/visualization_plan.json --outdir /app/work/figures
```

每个案例保留：

- `figure_manifest.json`：状态、输入 SHA256、环境、导出规格和逐图文件哈希；
- `source_data.csv`、`change_log.json`：分析基表和缺失/去重记录；
- `plot_data/*.csv`：每面板实际用于绘图的值、n、系列、颜色/点形或 bins；
- `mapping/*.json`：字段→位置/颜色/点形/线型/色标、坐标尺度、误差和显著性证据；
- `captions.md`：可独立阅读的图注和替代文本；
- 真实 `<figure>.svg`、`<figure>.png`（以及显式要求的 PDF/TIFF）；
- `run_log.json`：真实完成时间、seed 和依赖版本。

退出码 0 完整、3 部分完成、2 全部失败、1 输入/计划错误。失败产物保留并写清限制。

### 5. 自动审计 + 实际看图

```bash
python $SKILL/scripts/audit_figure.py --outdir /app/work/figures
```

审计读取实际 PNG 的像素、DPI、透明度与物理尺寸，解析 SVG 的可编辑 text 节点，检查 plot data、零基线、误差定义、对数轴排除记录和显著性证据，并计算配色对比度。`visual_audit.json` 的 pass 不是科研、无障碍或期刊合规证明。

必须用可用图像工具查看每张 PNG 的最终尺寸效果：检查裁切、刻度/单位、图例、字体、中文/希腊字母、显著性括号、面板字母、异常点与色标。发现问题后修订并重跑。若环境不能看图，在 result.json 明确“自动审计完成，人工视觉预览未完成”，不得声称已预览。

### 6. 交付 /app/output

尽早复制实际产物，包括 SVG、PNG、plot data、mapping、captions、manifest、plan、SQL、change log 和 run log。按契约把图件路径、选型理由、真实统计值、来源、不确定性和状态填入 result_values，再运行：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

`status` 只能 success/partial/failed，partial 必须说明限制。正式案例、对照和成绩由平台产生，不写预测分数。

## 异常处理

| 情况 | 处置 |
|---|---|
| 空表/全列缺失/无数值 | 该图明确失败并记录；可完成的其他图保留，整体 partial |
| 样本量不足 | 保留原始点；n=1 不伪造 SD/SE/CI，报告缺失误差定义 |
| 缺失或真值 0 | 按字典置缺失并保留 0；折线 NaN 断点，不静默连接 |
| 异常/重复 | 默认保留异常；去重只在计划声明且有依据时执行并记录 source_row |
| 类别过多 | 超过 8 类拒绝配色硬编码，要求分面/聚合/改编码 |
| 对数轴含 0/负值 | 默认报错；只有 `nonpositive=exclude` 才排除并逐行记录 |
| 柱状图对数轴 | 拒绝，避免与零基线冲突 |
| 字体缺失/中文乱码 | 自动选择已安装候选并记录字体；警告保留；看图失败则 partial |
| 显著性无证据 | 拒绝绘制该标注；不用 p 值猜星号 |
| SQLite 锁/损坏/权限/SQL 失败 | 保存真实错误、表和 SQL；不隐瞒失败 |
| 导出权限不足 | 保留已生成文件与 plot data，记录失败格式，不伪造预览 |

## 资源与最小示例

- `scripts/inspect_inputs.py`、`visualize.py`、`audit_figure.py`、`build_result.py`、`selftest.py`
- `references/methods.md`：图型、编码、误差、字体与导出原则及公开参考来源。
- `references/plan-schema.md`：完整计划字段与显著性证据格式。
- `references/runtime-contract.md`：Harbor 输出与预算。
- `examples/`：合成输入、真实计算的统计证据、计划、调用命令与文本示意输出；**不是正式案例答案或成绩**。

从 `$SKILL` 根目录运行：

```bash
python scripts/selftest.py
python scripts/visualize.py --plan examples/example_plan.json --outdir /app/work/demo_figures
python scripts/audit_figure.py --outdir /app/work/demo_figures
```

提交包遵循文本限制，不携带 PNG；实际执行会产生并审计真实 SVG/PNG。
