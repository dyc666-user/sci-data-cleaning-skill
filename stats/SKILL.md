---
name: research-stats
description: 对科研表格或 SQLite 数据执行可复核的描述统计、组间比较、相关与回归、效应量和置信区间，并生成克制的科研结果解释；先按数据字典处理缺失、异常候选和重复记录，检查设计与统计假设，保留清洗口径、代码、输入哈希、真实图形和运行日志，最后按 output_contract 生成 /app/output/result.json。适用于 statistical analysis、结果解读、t 检验/ANOVA/相关/回归、effect size、confidence interval、SQLite 数据分析及 /input/case.json + task.md 的固定科研案例。不用于样本量估算、实验设计、论文/PPT 写作，也不凭 p 值证明因果或实际意义。
---

# 科研统计分析与结果解读（设计优先 · 数值可复核）

## 适用边界

适用于任务明确要求描述统计、独立/配对组比较、相关、OLS 回归、列联表、效应量、置信区间和结果解释。输入可以是 CSV/TSV/JSON 或 SQLite。固定案例可能来自 UCI Concrete、Iris（bezdek 变体）或 Wine，但**不得根据数据集名称猜任务、字段、样本量或答案**，必须读取实际文件。

不执行实验方案设计、样本量估算、论文/PPT 写作；不把观察性关联写成因果；不因 Shapiro/Levene 的 p 值自动切换检验；不将缺失哨兵当 0，不静默删除异常或重复记录。

## Harbor 调用流程

`$SKILL` 指本 Skill 安装根目录（评测中为 `/skills/weekly-skill`），不要从当前工作目录猜脚本路径。Python 科学计算环境由平台提供；本地依赖见 `requirements.txt`，自建环境可运行 `python -m pip install -r $SKILL/requirements.txt`，评测环境已提供时不要重复安装。可用 `python $SKILL/scripts/selftest.py` 运行合成自测。

### 0. 先读契约、任务和字典

1. 读取 `/input/task.md`、`/input/case.json`、数据字典、字段/单位说明及数据库说明。记录 `case_id` 与 output_contract。
2. 用以下命令打印契约；最终 `result.json` 必须包含原契约全部字段与 `case_id`，不能只写文件路径代替契约要求的数值：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json --show-contract
```

3. 把研究问题写成估计目标：比较哪个结局、组的方向、独立还是配对、分析单位、显著性水平、需要哪些图。只执行任务要求的分析，避免反复换方法寻找显著性。

### 1. 原始输入画像

```bash
python $SKILL/scripts/inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
```

该步骤只读。CSV 给出编码、字段、缺失/哨兵候选、数值摘要、IQR 异常候选和重复行；SQLite 以 `mode=ro` 打开并列出表、schema、行数与逐表画像。检查：

- 主键与分析单位；完全重复不等于应删除的重复，近似重复需任务/字典依据。
- `-999`、`NA`、空白等只有经字典或任务确认才按缺失处理；真值 0 保留。
- 单位、数值与文本混排、分组标签、组内样本量、零方差、IQR 异常候选。
- SQLite 查询必须限定为单条 SELECT/WITH；引用实际表名和字段，保存查询文本。连接或查询失败要记录真实错误。

### 2. 写 analysis_plan.json

按 `references/plan-schema.md` 把任务翻译成显式计划：source（文件/表/只读查询）、缺失规则、去重动作、每项分析和图形。默认 `dedup.action=none`。默认独立两组 Welch t、多组 Welch ANOVA；只有任务或研究设计支持时才用 Student t、经典 ANOVA、秩检验或配对方法。多组不能套用两样本 t；配对数据必须给 `subject`。

统计假设是模型诊断，不是二分通行证。报告 Shapiro-Wilk（仅 3≤n≤5000 且非常量）与 Levene，同时结合原始散点/箱线图、设计和异常记录判断。若采用敏感性分析，须同时保留主分析和理由。

### 3. 执行确定性分析

```bash
python $SKILL/scripts/analyze.py --plan /app/work/analysis_plan.json --outdir /app/work/analysis
```

产物：`cleaned.csv`、`change_log.json`、`analysis_results.json`、`report.md`、`run_log.json` 和按任务生成的真实 PNG 图。每个主要比较绑定效应量与区间；多重两两比较默认使用 Holm 校正并同时保留原始/校正 p，经典 ANOVA 任务明确要求时可选择 Tukey HSD。所有随机 Bootstrap 使用计划中的 seed（默认 20261213，1000 次分层重抽样）。

脚本退出码：0 全部完成；1 输入/计划错误；3 部分完成。退出 3 时保留产物，读取 `limitations` 和失败项，不得改写为成功。

### 4. 自查数值与证据

```bash
python $SKILL/scripts/check_analysis.py --results /app/work/analysis/analysis_results.json \
  --cleaned /app/work/analysis/cleaned.csv --report /app/work/analysis/report.md
```

检查行数、来源哈希、p/CI 合法域、效应量、事后校正、系数数量和图形存在性。该检查不替代设计审查。另需人工核对：报告中的 n 与各检验完整案例口径一致，效应方向与组顺序一致，区间是总体参数/模型估计的不确定性而不是个体取值范围。

### 5. 交付 /app/output

尽早复制已完成产物到 `/app/output`，至少包括：

- `result.json`：原 output_contract 全字段、`case_id`、真实数值、状态、来源定位、不确定性；
- `analysis_results.json`、`report.md`、`cleaned.csv`、`change_log.json`、`run_log.json`；
- `analysis_plan.json` 与实际 SQL 查询文本（可另存 `query.sql`）；
- 任务要求的真实 PNG 图，不得伪造预览或写不存在的路径。

先填写 `/app/work/result_values.json`，再组装并校验：

```bash
python $SKILL/scripts/build_result.py --case /input/case.json \
  --values /app/work/result_values.json --out /app/output/result.json
```

`status` 只能是 success/partial/failed；partial 必须说明限制。材料缺失、无法判断、运行失败分开写。正式对照与成绩由平台产生，不写预测分数。

### 6. 结果解释规则

1. 先给方向、原始单位差值/效应量及 CI，再给检验统计量、自由度和精确 p；p 很小可写 `p<0.001`，不得写 `p=0.000`。
2. 区分“未拒绝零假设”与“证明无效/等效”；等效性需要预设等效界值和专门设计。
3. 区分统计显著与实际意义，不用固定效应量阈值替代领域判断。
4. 说明完整案例排除数、异常候选处理、重复规则、多重比较、诊断偏离及剩余不确定性。
5. 对完整 UCI 快照的推断统计，p/CI 依赖任务指定的抽样或随机化模型；若任务只要求描述该有限数据集，不额外宣称对更大总体的推断。

## 异常处理

| 情况 | 处置 |
|---|---|
| 空表/全列缺失/n 不足 | 报告 n=0 或不足原因；不返回伪 p 值；其他可完成分析继续并标 partial |
| 组内零方差 | Welch ANOVA 明确报错；描述结果保留；不用任意小数替换方差 |
| 单位或分组语义不明 | 停止相关推断并列出待确认字段；可交付描述画像 |
| 高缺失比例 | 报告逐字段/逐分析排除数；不自动删整表或填补 |
| IQR 异常候选 | 保留并定位 source_row；仅任务明确要求时做敏感性分析 |
| 主键冲突/重复 | 默认保留并报告；删除仅在计划显式声明且有依据时执行 |
| SQLite 锁/损坏/权限/查询失败 | 保存错误、表名和 SQL；改用实际 CSV 快照仅在任务允许时，不能隐瞒失败 |
| SciPy/Matplotlib 缺失 | 统计缺 SciPy 则停止推断并 partial；绘图缺 Matplotlib 时保留数值结果并注明图未完成 |
| 输出契约字段无法填写 | 不用占位符；填可核验的真实部分并在 uncertainty/limitations 说明 |

## 资源与最小示例

- `scripts/inspect_inputs.py`：CSV/SQLite 只读画像。
- `scripts/analyze.py`：描述、组比较、相关、OLS、列联表与真实图形。
- `scripts/check_analysis.py`：交付前结构与数值一致性检查。
- `scripts/build_result.py`：output_contract 提取与 result.json 校验。
- `scripts/selftest.py`：8 项合成单元测试，含与 SciPy 原生 Welch 实现的交叉核对。
- `references/methods.md`：统计口径、公式和解释边界；方法原则参考公开 MIT Skill，代码为本题重写。
- `references/plan-schema.md`：完整计划格式。
- `references/runtime-contract.md`：Harbor 交付和预算顺序。
- `examples/`：合成演示数据、计划和真实示意输出，**不是正式案例或成绩**。

```bash
mkdir -p /app/work/demo_input
cp $SKILL/examples/example_data.csv /app/work/demo_input/
python $SKILL/scripts/inspect_inputs.py --input-dir /app/work/demo_input --out /app/work/demo_inventory.json
python $SKILL/scripts/analyze.py --plan $SKILL/examples/example_plan.json --outdir /app/work/demo_output
python $SKILL/scripts/check_analysis.py --results /app/work/demo_output/analysis_results.json \
  --cleaned /app/work/demo_output/cleaned.csv --report /app/work/demo_output/report.md
```

示例的 source.path 使用相对路径；从 `$SKILL` 根目录运行，或把计划中的路径改为实际示例 CSV 的绝对路径。
