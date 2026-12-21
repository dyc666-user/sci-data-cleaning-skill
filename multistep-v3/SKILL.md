---
name: research-multistep-v3
description: 将科研 CSV/TSV/JSON/JSONL/XLSX 或 SQLite（含无表头 .data 与字段字典）一键推进到只读导入、清洗、统计、可编辑图件、报告、output_contract 绑定和独立复核。内置自动计划、Welch/Kruskal/配对方法、Pearson/Spearman/OLS/列联分析、字段级证据绑定、无法绑定时显式 null 与 partial、阶段归档、真实日志与 verification.json；适用于 multistep scientific analysis、UCI Concrete/Iris/Wine、SQLite、固定 output_contract 与预算受限评测。不用于论文写作、编造结果、事后选假设或因果认证。
---

# 多步骤科研数据分析 v3（自动计划 · 契约绑定 · 独立复核）

## 适用边界

同一实际数据源贯通五阶段：只读画像、清洗、统计、可视化、报告，并把计算结果绑定到任务要求的 `output_contract`。输入可能是 CSV/TSV、JSON/JSONL、XLSX、无表头 `.data`（字段名来自 case 字典）或真实 SQLite（多表，只读 SELECT/WITH）。固定案例可能为 UCI Concrete、Iris（bezdek 变体）或 Wine，但不得按数据集名称猜字段或答案；以 `/input/task.md`、`/input/case.json`、实际 schema 与契约字段为准。

本 Skill 不替代研究设计，不根据 p 值事后挑方法，不自动删除异常值，不把相关解释为因果。缺字段、缺列、样本不足或任务超出实现范围时，保留已完成产物并显式标 `partial` 或 `failed`。

## 快速开始

评测目录通常为 `/input` 与 `/app/output`，Skill 安装在 `/skills/weekly-skill`：

```bash
python /skills/weekly-skill/scripts/auto_pipeline.py \
  --input /input --work /app/work --output /app/output
```

一条命令完成：自动选源与计划 → 清洗/统计/图件/报告 → 契约绑定 → 独立复核 → 发布 `result.json`。默认参数即 `/input`、`/app/work`、`/app/output`；`--quiet` 抑制进度。`--plan` 可传入手工修改的计划，`--values` 可传入 `result_values.json` 覆盖字段。退出码：`0` 为成功或可用的 partial，`2` 为失败（仍写出结构化失败结果、限制与原输入快照）。

仅检查契约字段：

```bash
python /skills/weekly-skill/scripts/build_result.py --case /input/case.json --show-contract
```

## 自动流程做什么

1. **选源与读表**（`auto_plan.py` + `table_io.py`）：在 `case.json` 与输入目录中识别数据源；对 CSV/TSV 用 csv-aware 引号与列一致性评分选择分隔符，避免把多列文本误拆；自动编码探测；无表头 `.data` 优先按 case 的 `column_names`/`columns`/`data_dictionary` 命名；SQLite 以 `mode=ro`、`query_only=ON` 只读执行，保留表名、SQL 与库 SHA256。
2. **自动计划**：识别数值/类别列、目标列、分组列、配对设计；排除高基数 ID 列进入统计；按任务措辞与契约字段共同推断主结果，任务措辞权重高于契约字段名；按组数和设计选择 Welch t、Welch ANOVA、Kruskal 或配对检验，任务明确指定 Welch/ANOVA/Kruskal/t 检验时优先采用并保留诊断，并生成描述统计、Pearson/Spearman 相关、OLS、列联分析与对应图形。
3. **清洗与统计**（`analyze.py`）：只按任务/字典声明归一化缺失，`0` 保持真值；默认不删异常；仅当任务要求清洗/去重或契约字段明确出现 `duplicate`/`dedup`/`去重`/`重复` 时才删除完全重复行；否则保留并在 cleaning 与敏感性中报告数量。逐分析记录 `observation_accounting`（原缺失、无效数值、未请求组、不完整配对、分析行），并做质量汇总与敏感性检验。
4. **可视化**（`visualize.py` + `audit_figure.py`）：同一清洗规则生成 SVG/PNG、source data、逐面板 plot data、mapping 与视觉审计；显著性标注必须回指 analysis 的 p 值证据；面板 `where` 与统计 groups 集合一致。
5. **报告与跨阶段审计**（`run_pipeline.py`）：报告数值由图注与统计结果程序化回填；比较 case_id、输入 SHA256、清洗后行数与去重口径；发布时逐文件计算 SHA256；失败保留真实命令、退出码与 stdout/stderr。
6. **契约绑定与复核**（`auto_result.py` + `verify_outputs.py`）：见下节。

## 契约、证据与状态

- `result.json` 根层保留 `case_id` 和契约要求的全部字段，并在 `output_contract` 镜像同一组字段；不把 JSON-Schema 的 `properties`、`required`、`$defs` 等元键泄露到结果根层。
- 每个绑定字段在 `field_evidence` 记录来源文件、JSON Pointer、方法和值预览；未解析字段及候选在 `contract_binding.json`。人工修订通过 `--values`，覆盖内容同样写入证据。
- 无法可靠绑定的字段保留 `null`，写入 `limitations` 与 `contract.unresolved`，绝不猜数或编造；状态按验证结果推导：仅当流水线状态成功、契约字段全部非占位、独立复核全部通过时 `status=success`；否则 `partial`；失败步骤为 `failed`。
- `verification.json` 由独立 NumPy/SciPy 从 `analysis/cleaned.csv` 重算描述统计、相关、组检验与回归，核对 manifest 哈希、图片 PNG/SVG 有效性、图像 mapping 计数与显著性证据、报告数字回填与相对路径；任一失败会降低状态并写入限制。
- 失败结果仍包含 `case_id`、`limitations`、原输入快照与可读错误，便于审计；不向 stdout 打印密钥或环境变量。

## 复杂案例的手动路径

自动计划不适用（特殊模型、复杂多表连接、非标准图形或需要用户指定 groups）时，可编辑计划再跑：

```bash
python /skills/weekly-skill/scripts/auto_plan.py \
  --input /input --work /app/work/plan_stage \
  --out /app/work/plan_stage/pipeline_plan.json
# 按 references/pipeline-plan.md 编辑 /app/work/plan_stage/pipeline_plan.json
python /skills/weekly-skill/scripts/run_pipeline.py \
  --plan /app/work/plan_stage/pipeline_plan.json \
  --work /app/work/pipeline_run --output /app/work/out_stage
python /skills/weekly-skill/scripts/auto_result.py \
  --case /input/case.json --task /input/task.md --output /app/work/out_stage
```

也可以直接使用 `auto_pipeline.py --plan <edited_plan.json>`。`run_pipeline.py --resume` 仅在计划和源指纹未变且步骤与审计均成功时复用检查点；指纹变化必须使用新空目录。每次发布前 `auto_pipeline.py` 会把旧输出归档到 `work/archive/<previous_case_id>_<timestamp>`，不把旧 case 的残留混入新结果。

## 异常处理

| 情况 | 处置 |
|---|---|
| 找不到可读数据、空表、缺列 | 不编造统计；写出 failed 结果与限制，保留 case/task 快照与真实错误 |
| 无表头且无字段字典 | 使用 `col_1..col_N` 并写入候选绑定与警告；能由契约字段名匹配的仍绑定，否则 null/partial |
| 缺失、0、重复、异常 | 仅按声明归一化缺失；0 不置缺失；重复仅在要求去重时删除，否则保留计数；IQR 异常只标记 |
| 样本量不足或方差为 0 | 不伪造 SD/SE/CI、检验或误差线；返回真实限制或 failed |
| 假设不成立或样本很小 | 报告诊断与适用边界；自动选择 Welch/Kruskal 并记录备选方法；不以 p>0.05 证明正态或方差齐性 |
| SQLite 锁、损坏、权限或 SQL 失败 | 只读连接，保留表、SQL 与真实错误；不修改原库 |
| 契约字段无法绑定或字段名歧义 | 保留已绑定字段，未解析字段 null，`contract.unresolved` 与 limitations；可手工 `--values` 后重跑复核 |
| 字体/渲染/导出失败 | 保留 SVG/plot data 等已有产物；记录警告，未完成预览不称成功 |
| 上游失败或中断重跑 | 失败检查点与日志保留；旧输出归档；新 case 使用新目录，绝不混用证据 |
| 报告与结果不一致 | 跨阶段审计或独立复核失败；回到 JSON 与生成器修复，不手改正文数字 |

## 预算、运行时与依赖

- 平台预算通常为 64 次模型请求、900 秒、16384 tokens；脚本为确定性本地计算，不调用网络，也不消耗模型请求；只需在需要判断复杂案例时阅读少量日志/报告。
- 本地 Python 3.12，依赖 `numpy`、`pandas`、`scipy`、`matplotlib`（见 `requirements.txt`），科学计算镜像通常已满足；`statsmodels` 非必需。
- 本地实测三个 UCI 案例各约 25–45 秒（含 SVG/PNG 导出与独立复核），总输出约 0.5–1 MB/案例；预算内建议只保留 final output，不保留临时 stage。

## 自测与公开验证

从 Skill 根目录运行：

```bash
python scripts/selftest_v3.py
python scripts/validate_real_data.py
python scripts/selftest_stats.py
python scripts/selftest_visualization.py
python scripts/selftest.py
python scripts/selftest_v2.py
```

- `selftest_v3.py`：合成组比较/JSON Schema、回归/字段列表、SQLite、无表头 `.data` + 字典、缺失数据失败与重跑归档、`--values` 覆盖、篡改检测；最近一次本地运行 **119 项通过、0 失败**。
- `validate_real_data.py`：公开 UCI Iris（150 行，删除 3 条完全重复后 147 行）、Wine（178 行）、Concrete（1030 行，未要求去重则保留）端到端；最近一次 **26/26 项检查通过**，三案例均 `success` 且独立复核 `pass`。这是本地自检，不是平台成绩。
- 详细记录见 `validation/real_data_summary.json`；旧版测试脚本保留用于回归。

## 资源

- `scripts/auto_pipeline.py`：一键入口；`auto_plan.py`：选源/计划；`table_io.py`：稳健读表与 SQLite。
- `scripts/analyze.py`、`visualize.py`、`run_pipeline.py`：统计/图件/审计核心。
- `scripts/auto_result.py`：契约绑定与结果生成；`verify_outputs.py`：独立复核；`common.py`：共享规范与原子写入。
- `scripts/inspect_inputs.py`、`check_analysis.py`、`audit_figure.py`、`build_result.py`：分阶段 CLI 与手工路径。
- `references/pipeline-plan.md`、`methods.md`、`runtime-contract.md`：计划字段、方法和评测边界。
- `examples/`：精简合成输入与计划（不含二进制产物）；运行时会生成 SVG/PNG。提交包只含文本与 JSON/CSV，不打包运行时二进制、日志或缓存。
