---
name: research-multistep-v2
description: 将科研 CSV/TSV/JSON 或 SQLite 从只读导入、字段/缺失/重复核查推进到统计、可编辑图件和自动报告；显式 groups 筛选与面板 where 对齐，逐分析记录缺失/无效/未请求组/不完整配对的 observation_accounting，保留源与计划指纹、真实日志、严格断点续跑、跨阶段审计、plot data、代码和同源数字回填。适用于 multistep scientific analysis、清洗→统计→可视化→报告、UCI Concrete/Iris/Wine、SQLite 查询及固定 output_contract。不用于论文/PPT 写作、无数据编结果、事后选择假设或因果认证。
---

# 多步骤科研数据分析（同源计算 · 检查点 · 可恢复）

## 适用边界

将同一实际数据源和显式计划贯通五个阶段：只读画像、清洗、统计、可视化、报告。固定案例可能为 UCI Concrete、Iris（bezdek 变体）或 Wine 及 SQLite；必须读取实际 task、数据字典和 schema，不能按名称猜字段或答案。

本 Skill 不替代研究设计，不根据 p 值事后挑选方法，不自动删除异常，不把相关解释为因果。多表主键对齐、复杂实验设计、未实现的模型或图像任务，应保留已完成步骤并明确 partial。

## 核心机制

`run_pipeline.py` 调用同一目录的确定性 CLI，依次执行：

1. `inspect_inputs.py`：源哈希、类型、schema、缺失/哨兵、IQR 候选与重复画像；
2. `analyze.py` + `check_analysis.py`：按显式规则清洗和统计，指定 groups 真正筛选并控制顺序；逐分析 observation_accounting 区分原缺失、无效数值、未请求组和不完整配对，账本必须平衡且原样进入报告；检查样本量、CI/p 域、效应量与事后校正；
3. `visualize.py` + `audit_figure.py`：按相同清洗规则出图，保存 plot data/mapping，检查真实 SVG/PNG；
4. 自动报告：直接嵌入统计生成报告和图注，不手工转录数字；
5. 跨阶段审计：比较 case_id、输入 SHA256、清洗后行数和去重口径；同一 group/outcome 的箱线/柱状图必须以面板 `where` 匹配统计 groups；检查完整统计报告已嵌入；发布时逐文件计算 SHA256。

计划和源文件指纹相同的 `--resume` 才复用已成功的检查点。指纹变化一律使用新空 work/output；无既有 state 时不得对非空目录 resume，避免旧 work 或 output 残留混入新版本。失败步骤保留真实命令、退出码、stdout/stderr，能完成的下游不静默丢弃。

## Harbor 标准流程

`$SKILL` 为安装根目录（评测中 `/skills/weekly-skill`）。依赖见 `requirements.txt`；平台 scientific-python 已满足时不联网安装。

### 0. 读取任务、字典与契约

读取 `/input/task.md`、`/input/case.json`、字段语义、单位、主键、实验设计、统计/图形要求和 output_contract。先执行：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
```

区分原始值、清洗规则、分析计划与结果；不要把输出契约的字段名当成数据列名。

### 1. 编写单一流水线计划

按 `references/pipeline-plan.md` 创建 `/app/work/pipeline_plan.json`，至少包含 case_id、input_dir、source、units、缺失/去重、seed，以及 analyses 或 figures。所有相对路径以计划文件所在目录为基准。

- 缺失只按任务/字典声明，0 保持真值；默认不去重、不删异常。
- 统计先根据独立/配对、组数和任务目的选方法，auto 是两组 Welch t、多组 Welch ANOVA；不做假设诊断驱动的显著性搜寻。
- 只比较指定组时在 analysis 写 `groups`；对应箱线/柱状图每个面板写 `where:{"组列":[...]}`，集合必须一致，不能只靠 category_order 排序。
- 阅读每项 observation_accounting，确认输入行数等于各排除类与分析行数之和；无效数值不得写成原缺失。
- 图型与聚合层级必须匹配统计口径；柱状零基线、折线缺失断点、误差定义写入图注。
- 若显著性括号尚无真实证据，第一轮不要填写。先取得 `analysis_results.json` 的实际校正 p，再用新计划、新目录重跑，不能预填估值。

### 2. 一次执行完整链条

```bash
python $SKILL/scripts/run_pipeline.py \
  --plan /app/work/pipeline_plan.json \
  --work /app/work/pipeline_run \
  --output /app/output
```

`work` 与 `output` 必须是分开的非嵌套目录；非空目录不加 `--resume` 会拒绝运行，防止误覆盖。退出码：0 完整、3 部分完成、2 失败、1 计划/路径预检错误。部分完成仍发布可用产物和明确限制。

中断后在计划与源未变时恢复：

```bash
python $SKILL/scripts/run_pipeline.py \
  --plan /app/work/pipeline_plan.json \
  --work /app/work/pipeline_run --output /app/output --resume
```

只有步骤和其审计均成功且文件存在才跳过。计划或源哈希变化时改用新目录，不混合旧结果。

### 3. 检查真实产物与数字

阅读 `/app/output/pipeline_audit.json`、`pipeline_state.json`、`report.md`、各步骤日志和统计/图件审计。必须查看实际 PNG 的裁切、字体、坐标、单位、图例、显著性括号和异常点；无法看图就明确“自动审计完成，视觉预览未完成”。

输出包括：

- `input_inventory.json`、`pipeline_state.json`、`pipeline_audit.json`、`pipeline_manifest.json`；
- `analysis/`：清洗表、change log、analysis_results、统计报告、诊断图和运行日志；
- `figures/`：真实 SVG/PNG、source data、逐面板 plot data、mapping、captions 和视觉审计；
- `report.md`：同源统计数值、图件、图注、检查点与失败限制；
- `code/`：实际执行脚本；`pipeline_plan.json` 为路径解析后的计划，另存原始计划；
- `logs/`：真实命令、退出码与输出。

### 4. 按契约交付 result.json

根据实际结果填写 `result_values.json`，包括要求的统计值、图件/代码路径、规则、来源、不确定性和状态。不要用“见报告”替代契约要求的数值。

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

status 只能 success/partial/failed，partial 必须说明限制。正式案例、白板、对照和成绩由平台产生，不写预测分数。

## 异常处理

| 情况 | 处置 |
|---|---|
| 空表、全列缺失、字段/类型不符 | 对应分析失败并记录实际字段；其他可完成步骤保留，整体 partial/failed |
| 缺失、0、重复、异常 | 缺失按声明；0 不置缺失；默认不重复删除；IQR 异常只标记 |
| 样本量不足或方差为 0 | 不伪造 SD/SE/CI、检验或误差线；返回真实错误/限制 |
| 假设不成立或样本很小 | 报告诊断与适用边界；不用“p>0.05”证明正态/方差齐性 |
| SQLite 锁、损坏、权限或 SQL 失败 | 只读连接，保留表、SQL 和真实错误；不改原库 |
| 对数轴非正值 | 默认报错；显式排除时逐行记录；柱状图拒绝对数轴 |
| 字体/渲染/导出失败 | 保留 SVG/plot data 等已产物；记录警告，未完成预览不称成功 |
| 上游失败 | 保存失败检查点与日志；不伪造下游结果，可用独立步骤继续 |
| 中断/重跑 | 同指纹 `--resume`；不同指纹用新目录，绝不混用 |
| 报告与结果不一致 | 跨阶段审计失败；回到 JSON 和生成器修复，不手改正文数字 |

## 资源、示例与自测

- `scripts/run_pipeline.py`：检查点、续跑、报告、跨阶段审计与发布。
- `scripts/inspect_inputs.py`、`analyze.py`、`check_analysis.py`、`visualize.py`、`audit_figure.py`、`build_result.py`。
- `references/pipeline-plan.md`：统一计划和统计/图型字段。
- `references/methods.md`：方法、审计证据和边界；`runtime-contract.md`：Harbor 与预算。
- `examples/`：人工合成输入、真实统计证据、计划和文本示意输出，不是正式答案。

从 `$SKILL` 根目录运行：

```bash
python scripts/selftest_stats.py
python scripts/selftest_visualization.py
python scripts/selftest.py
python scripts/selftest_v2.py
python scripts/run_pipeline.py --plan examples/example_plan.json \
  --work /tmp/multistep_work --output /tmp/multistep_output
```

提交包只含文本；实际运行会生成并保留 SVG/PNG 等运行时产物。
