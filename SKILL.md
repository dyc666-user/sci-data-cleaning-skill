---
name: sci-data-cleaning
description: 按数据字典与清洗工单清洗科研表格数据（尤其是已发表论文汇总表的转录件，含注入的存储/编码故障），修复乱码与分隔符/编码问题、识别哨兵缺失值、按单位/QC 规则做无损换算与标记、识别重复记录，生成与结果表数字一致的质量报告和 record 级变更日志，并按 output_contract 产出 result.json。当任务要求 cleaning/cleansing scientific tables、data dictionary、workorder、unit/QC rules、quality report、/input/case.json + /app/output/result.json 时使用。不用于统计建模与假设检验、图表美化、论文写作或 PPT 制作，也不对缺失/无效源值做任何填补（imputation）。
---

# 科研表格数据清洗（字典驱动 · 可复跑 · 可核对）

## 适用条件与边界

- 适用：组织方提供任务说明、原始表（可能含乱码、哨兵值、单位混写、千分位、近似重复等存储/编码故障）、数据字典、逐指标单位/QC 规则与清洗工单（workorder）的清洗任务。
- 不适用：统计建模与假设检验、数据库运维、图表美化、论文/PPT 写作。
- 硬性约束（来自题面与组织方说明）：
  1. **不得对缺失/无效源值做填补**（不许列均值/中位数/插值/模型填补），也不许由汇总表反推总体统计量。
  2. **不得静默修改**：每个改动须有变更记录（行、列、原值、新值、规则、动作）；拿不准的值标记（flag）并保留原值，不删除。
  3. 报告中的每个数字必须能从结果表与变更日志重算得到。
  4. 不依据文件标签或领域标签臆造内容；以实际读到的文件为准。不存在预设的 quality-gold 文件。

## 运行环境约定（Harbor 评测）

- 输入：`/input/case.json` 与 `/input/task.md`；材料文件按题面提供（通常在 `/input/` 下，先 `ls` 确认，不要假设文件名）。
- 工作区：`/app/work`；最终交付：`/app/output`，其中必须含 `result.json`（含 `case.json` 中 output_contract 要求的全部字段和 `case_id`）。
- 预算：64 次模型请求 / 900 秒 / 每次响应 16384 tokens。**让脚本做逐行处理，模型只读 profile、规则与抽样**，不要逐行人工改表。
- 本 Skill 安装于 `/skills/weekly-skill`；脚本路径以此根目录解析（下文用 `$SKILL` 指代）。

## 标准流程（按序执行）

**第 0 步 读规则再动手。** 先读 `task.md`、`case.json`（记录 `case_id` 与 `output_contract`）、数据字典、单位/QC 规则、清洗工单。工单与字典是规则来源；任何与脚本默认行为冲突之处以工单为准。用 `$SKILL/scripts/build_result.py --case /input/case.json --show-contract` 打印 output_contract，确定最终要填的字段。

**第 1 步 快照与画像。** 把 `/input` 中将被处理的原始文件原样复制到 `/app/work/snapshot/`（只读备份，保证可回退）。对每个表格运行：

```
python $SKILL/scripts/profile_table.py --input <原始表> --out /app/work/profile_<名>.json
```

阅读 profile：编码候选、分隔符、列名、疑似乱码列、疑似哨兵值、非数值混入、疑似重复键。profile 是建议，最终规则以工单/字典裁定。

**第 2 步 编写 rules.json。** 按 `references/rules-config.md` 的格式，把工单与字典逐字段翻译成规则：列重命名、哨兵值列表、单位换算（from/to/factor，含有效位策略）、QC 范围、重复键与处置动作。拿不准的字段动作一律 `flag`（保留原值并在报告中说明），不猜。

**第 3 步 执行清洗。**

```
python $SKILL/scripts/clean_table.py --input <原始表> --rules /app/work/rules.json \
    --outdir /app/work/clean_<名> --case-id <case_id>
```

产物：`cleaned.csv`（UTF-8）、`change_log.jsonl`（逐条变更/标记）、`qc_report.json`、`qc_report.md`。脚本只执行 rules.json 显式声明的修复；未声明的异常只标记不修改。

**第 4 步 一致性自检（报告数字 = 结果表数字）。**

```
python $SKILL/scripts/check_consistency.py --cleaned /app/work/clean_<名>/cleaned.csv \
    --changelog /app/work/clean_<名>/change_log.jsonl --qcreport /app/work/clean_<名>/qc_report.json
```

退出码非 0 时必须修正后重跑，不得交付不一致的报告。

**第 5 步 汇总到 /app/output。** 复制 `cleaned.csv`、`qc_report.*`、`change_log.jsonl`、`rules.json` 到 `/app/output/`；多表/多文件按工单组织子目录。生成 `result.json`：

```
python $SKILL/scripts/build_result.py --case /input/case.json --values /app/work/result_values.json --out /app/output/result.json
```

`result_values.json` 由你按 output_contract 逐字段填写真实值（路径、状态、不确定性、来源定位）。脚本校验字段齐全、非占位符，缺字段时退出码非 0。`status` 只允许 `success` / `partial` / `failed`；部分完成必须写明限制。

**第 6 步 早存与增量改进。** 时间或请求预算紧张时：先交付诚实的状态与已完成的表（`partial` + 已完成部分的全部证据），再在剩余预算内改进。**第 1–5 步中任何脚本失败**，把错误原文记入 `result.json` 的 `uncertainty`/异常说明并保留现场（/app/work 不删）。

## 异常处理速查

| 情况 | 处置 |
|---|---|
| 文件无法解码/损坏 | profile 记录候选编码与失败原因；result 标记该表 `failed`，不臆造内容 |
| 空表 / 全列缺失 | 正常产出：行数为 0、缺失率如实写；不报错退出 |
| 编码乱码但无对应规则 | 只 flag 不修复；在不确定性中说明疑似故障类型 |
| 单位不明或字典未覆盖 | 不换算，原值保留并 flag；报告中单列"单位未决" |
| 主键冲突 / 近似重复 | 默认只标记分组不删除；工单明确要求去重时才按声明动作执行 |
| 值超 QC 范围 | 保留原值 + flag + 理由；不盖帽、不剔除，除非工单显式要求 |
| 权限不足 / 工具缺失 | 如实记录失败步骤与错误，交付 partial |

## 资源清单

- `scripts/profile_table.py` — 表格画像（编码/分隔符/哨兵/乱码/重复候选），只读不改。
- `scripts/clean_table.py` — 规则驱动的确定性清洗引擎（stdlib 单文件，Python ≥3.8，无第三方依赖）。
- `scripts/check_consistency.py` — 报告数字与结果表/变更日志的一致性重算校验。
- `scripts/build_result.py` — 从 case.json 提取 output_contract 并组装校验 result.json。
- `references/rules-config.md` — rules.json 完整字段说明与示例。
- `references/fault-taxonomy.md` — 存储/编码故障分类、判定线索与安全修复策略。
- `references/runtime-contract.md` — 输入输出布局、result.json 与评分关注点对照。
- `examples/` — 最小调用示例（合成数据，**仅为接口示意，非正式案例**）：输入、rules.json、调用命令、示意输出。

## 最小示例（示意）

```
python $SKILL/scripts/profile_table.py --input $SKILL/examples/example_raw.csv --out /tmp/profile.json
python $SKILL/scripts/clean_table.py --input $SKILL/examples/example_raw.csv \
    --rules $SKILL/examples/example_rules.json --outdir /tmp/clean_demo --case-id EXAMPLE-DEMO
python $SKILL/scripts/check_consistency.py --cleaned /tmp/clean_demo/cleaned.csv \
    --changelog /tmp/clean_demo/change_log.jsonl --qcreport /tmp/clean_demo/qc_report.json
```

示意输入与输出见 `examples/`（其中数值为演示用合成数据，不代表正式案例答案）。
