# 提交说明：research-multistep-v3 —— 自动计划、契约绑定与独立复核

## 好任务

多步骤科研分析的错误会沿“选源→读表→清洗→统计→图件→报告→契约字段”传播。无表头 `.data` 被当成表头、分隔符误判导致列数膨胀、重复行口径不明、组检验目标被契约字段名带偏、数值无法绑定到 `output_contract` 时静默留空，都会让产物看似完整但数值或状态不可信。

本题正式案例包含完整 UCI Concrete、Iris（bezdek 变体）、Wine 及真实 SQLite 数据库。v3 继续以实际 task、schema、查询和 `output_contract` 为事实源，不按数据集名称猜字段或答案；同时把“无法可靠绑定”显式暴露为 `null` 与 `partial`，而不是猜测。

## 好作品

在保留 v2 同源五阶段流水线、观测账本、指定组筛选、严格恢复边界与真实审计的基础上，v3 新增或强化：

1. **一键自动入口**：`auto_pipeline.py --input /input --work /app/work --output /app/output` 串起自动选源与计划、执行、契约绑定、独立复核与发布；旧输出按旧 `case_id` 归档到 `work/archive/`，失败阶段保留真实日志与快照。
2. **稳健读表与无表头字典**：`table_io.py` 用 csv-aware 引号与列一致性评分选择分隔符，修复类似 Concrete 被误拆为 53 列的问题；支持 CSV/TSV/JSON/JSONL/XLSX、只读 SQLite（`mode=ro` + `query_only=ON`）、无表头 `.data` 按 case 的 `column_names`/`columns`/数据字典命名；无字典时生成 `col_1..N` 并记录警告。
3. **自动计划与目标推断**：识别数值/类别/目标/分组/配对与高基数 ID 列；按组数和设计选择 Welch t、Welch ANOVA、Kruskal、Student t、单因素 ANOVA 或配对检验，任务明确指定 Welch/ANOVA/Kruskal/t 检验时优先采用并保留诊断；任务措辞在目标推断中优先于契约字段名，避免契约字段里的另一个列名把主结果带偏。
4. **可审计的去重策略**：仅当任务要求清洗/去重或契约字段明确出现 `duplicate`/`dedup`/`去重`/`重复` 时删除完全重复行；否则保留重复并报告“发现/删除/保留”数量，同时在 cleaning 与敏感性中保留口径。
5. **契约绑定与字段证据**：`auto_result.py` 从计算结果构建规范化事实索引，把字段绑定到 `case_id` 根层及 `output_contract` 镜像；每个字段在 `field_evidence` 记录来源文件、JSON Pointer 与方法，未解析字段在 `contract_binding.json` 列出候选；支持 `--values` 人工修订并复核；精确字段名匹配优先于模糊 token 相似度，避免 `petal_length`/`petal_width` 等被近似串味。
6. **独立复核与状态推导**：`verify_outputs.py` 从 `analysis/cleaned.csv` 用 NumPy/SciPy 独立重算描述统计、相关、组检验与回归，核对 manifest 哈希、PNG/SVG 有效性、mapping 计数、显著性证据、相对路径与报告数字回填，写出 `verification.json`。仅当流水线成功、契约字段无占位、独立复核通过时状态为 `success`；否则 `partial`/`failed`，不乐观标成功。
7. **失败语义**：缺数据、缺列、规划失败或写入失败仍输出带 `case_id`、限制、原输入快照与真实错误的结构化失败结果；可完成步骤的产物保留，不伪造下游数值或状态。

公开方法参考 K-Dense-AI scientific-agent-skills 的原始数据保留、误差定义和真实导出检查原则：https://github.com/K-Dense-AI/scientific-agent-skills 。实现为本作者组件的独立改进，未复制正式案例答案。

## 好效果

以下为本地自测与公开数据验证，不是平台成绩，不预测正式分数。

- **合成回归**：`selftest_v3.py` 最近一次 **119 项通过、0 失败**，覆盖组比较/JSON Schema、回归/字段列表、SQLite、无表头 `.data` + 字典、缺失数据失败与重跑归档、`--values` 覆盖、篡改检测；旧版 `selftest.py`、`selftest_v2.py`、`selftest_stats.py`、`selftest_visualization.py` 保留用于回归。
- **真实 UCI 端到端**：`validate_real_data.py` 最近一次 **26/26 项检查通过**，三个案例均 `status=success` 且 `verification=pass`：
  - Iris：150 行，3 条完全重复，按要求去重后 147 行；`petal_width_mean=1.2088435374149662`，`correlation_petal_length_petal_width=0.9618827517033718`，Kruskal p 与独立计算一致。
  - Wine：178 行；`mean_alcohol=13.00061797752809`，`correlation_alcohol_proline=0.6437200371782136`，分组检验/效应量字段全部绑定；任务措辞使主目标为 `alcohol` 而非契约字段名中的 `proline`。
  - Concrete：1030 行，任务未要求去重则保留全部行；`mean_strength=35.8178358261136`，`sd_strength=16.705679174867946`，8 预测变量 OLS `R²=0.6154647342687214`、`RMSE=10.354313243016428`，与独立重算一致。
- **性能**：本地三案例各约 25–45 秒，含 SVG/PNG 导出与独立复核；脚本不调用网络，不消耗模型请求，适配 64 次请求/900 秒/16384 token 预算。
- **公开仓库**：https://github.com/dyc666-user/sci-data-cleaning-skill

这些结果证明合成与公开数据场景下的接口、绑定、复核和失败语义；正式案例及基础 Agent 对照仍由平台统一执行，最终分数以平台为准。
