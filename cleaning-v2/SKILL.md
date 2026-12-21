---
name: research-data-cleaning-v3
description: 按数据字典与清洗工单清洗科研表格，尤其是已发表汇总表转录件中的存储/编码故障；读取 CSV/TSV/xlsx/Markdown 表，从数据字典起草字段级规则，修复乱码、哨兵缺失、全角/千分位、同列混合单位和近似重复，按声明排除脚注行，保留重复组字段冲突、record 级规则来源、原始行 lineage、SHA256 与确定性回放，生成字段级问题清单、缺失率图、与最终表一致的质量报告和 result.json，并做跨表主键对齐检查。当任务涉及 scientific table cleaning、data dictionary、workorder、unit/QC rules、quality audit、/input/case.json + /app/output/result.json 时使用。不用于统计建模/总体推断、图表美化或 PPT，也不对缺失/无效源值填补。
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

profile 支持 CSV/TSV/xlsx/Markdown 表（xlsx 用标准库直接解析，不依赖 openpyxl）。阅读 profile：格式、编码候选、分隔符、列名、疑似乱码列、疑似哨兵值、非数值混入、疑似重复键、`suspected_note_rows`（疑似脚注/说明行）。profile 是建议，最终规则以工单/字典裁定。

**第 2 步 编写 rules.json（先起草，再按工单修订）。** 若材料含数据字典（CSV/TSV/xlsx/JSON/Markdown 表均可），先运行：

```
python $SKILL/scripts/draft_rules.py --dictionary <数据字典> --input <原始表> \
    --profile /app/work/profile_<名>.json --out /app/work/rules_draft_<名>.json
```

草稿把字典中的字段名/类型/来源单位/范围/缺失码/主键逐条翻译成规则并写 `source`，范围默认 `range_basis: pre_conversion`（字典阈值按来源单位给出）。**草稿不是答案**：它不猜单位换算因子、乱码模式、编码与脚注行，这些列在 `_draft.todo`，由你依据工单与 profile 补齐；字典未覆盖的表头列只保留原值。随后按 `references/rules-config.md` 修订：列重命名、哨兵值、单列单位因子或同列 `unit_map`、有效位、QC 范围及其换算前/后口径、重复键与处置动作；已发表表格末尾的 "Note:/Source:" 行用 `footer_pattern` 或 `skip_rows` 显式排除（排除行逐条进入 change_log，不静默丢行）。每条字段规则和 dedup 写 `source`（文件名+节/条目），并用 `record_id_column` 指定稳定记录标识。拿不准的字段只 flag。未知规则列、重名输出、错位行、不完整单位规则会被拒绝，不能静默继续。多表任务每表一份 rules.json。

**第 3 步 执行清洗。**

```
python $SKILL/scripts/clean_table.py --input <原始表> --rules /app/work/rules.json \
    --outdir /app/work/clean_<名> --case-id <case_id>
```

产物：`cleaned.csv`、`change_log.jsonl`、`qc_report.json/md`（含逐列计数与 `field_issue_list` 字段级问题清单）、`qc_missing.svg`（逐字段缺失率前后对比，确定性生成）、`row_lineage.json`、`rules_snapshot.json`、`run_log.json`。每个变更含 change_id、原始行、record_id、字段、原值/新值、规则、动作和可声明的 rule_source；qc 记录输入/规则/结果/日志/lineage/图的 SHA256。脚本只执行 rules.json 显式声明的修复；未声明的异常只标记不修改。

**第 3b 步 多表时的主键对齐（建议性）。** 多张表共享同一键（如 sample_id）时：

```
python $SKILL/scripts/check_keys.py --table A=/app/work/clean_A/cleaned.csv --table B=/app/work/clean_B/cleaned.csv \
    --key sample_id --out /app/output/key_alignment.json
```

报告各表键缺失/重复、相对全集缺少的键与两两差异；只报告，不自动连接、不补行。

**第 4 步 一致性自检（报告数字 = 结果表数字）。**

```
python $SKILL/scripts/check_consistency.py --cleaned /app/work/clean_<名>/cleaned.csv \
    --changelog /app/work/clean_<名>/change_log.jsonl --qcreport /app/work/clean_<名>/qc_report.json \
    --input <原始表> --rules /app/work/rules.json
python $SKILL/scripts/verify_replay.py --input <原始表> --rules /app/work/rules.json \
    --outdir /app/work/clean_<名>
```

一致性检查按**最终表**重算缺失数/缺失率，按日志重算动作计数、脚注排除数与文件哈希，核对 `field_issue_list` 与逐列数字一致、`qc_missing.svg` 哈希一致；输入侧缺失和动作次数另列，不在去重后混用分母。回放从原始输入+规则重新运行，逐字节比较 cleaned/change_log/row_lineage/qc_missing.svg，并比较去除生成时间后的 qc。两者退出码非 0 时必须修正后重跑，不得交付不一致或不可复现的报告。

**第 5 步 汇总到 /app/output。** 复制 `cleaned.csv`、`qc_report.*`、`qc_missing.svg`、`change_log.jsonl`、`row_lineage.json`、`rules_snapshot.json`、`run_log.json` 和 `replay_check.json`；多表按工单组织子目录，不能把多张表的计数混成一个总数。生成 `result.json`：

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
| xlsx 损坏或指定 sheet 不存在 | 记录错误与可用 sheet 列表；按工单确认后重试，不猜测其他表 |
| 表尾 "Note:/Source:" 说明行导致错位 | 不手改输入；在 rules 中声明 `footer_pattern`/`skip_rows`，排除行逐条记入 change_log；未声明时仍拒绝错位行 |
| 编码乱码但无对应规则 | 只 flag 不修复；在不确定性中说明疑似故障类型 |
| 单位不明或字典未覆盖 | 不换算，原值保留并 flag；报告中单列"单位未决" |
| 主键冲突 / 近似重复 | 默认标记重复组并逐字段标出冲突，全部保留；只有工单明确要求去重才按声明动作执行，冲突不静默裁决 |
| 同列单位混写 | 仅按 unit_map 逐项换算；未声明单位保留原值并记 unit_parse flag |
| 规则列不存在 / 输出重名 / 错位行 | 拒绝运行并定位规则或原始行；先依据字典/分隔符修复配置，不静默丢列 |
| 值超 QC 范围 | 保留原值 + flag + 理由；不盖帽、不剔除，除非工单显式要求 |
| 权限不足 / 工具缺失 | 如实记录失败步骤与错误，交付 partial |

## 资源清单

- `scripts/profile_table.py` — 表格画像（格式/编码/分隔符/哨兵/乱码/重复候选/疑似脚注行），只读不改。
- `scripts/draft_rules.py` — 数据字典 → rules.json 草稿（每条规则带 source，不猜换算因子）。
- `scripts/clean_table.py` — 规则驱动的确定性清洗引擎（Python ≥3.8，仅标准库 + table_io，无第三方依赖）。
- `scripts/table_io.py` — CSV/TSV/xlsx/Markdown 表读取（标准库实现）。
- `scripts/check_consistency.py` — 最终表、动作日志、字段清单、图与 SHA256 一致性重算校验。
- `scripts/verify_replay.py` — 原始输入+规则的独立临时回放与逐字节比较。
- `scripts/check_keys.py` — 跨表主键对齐检查（只读、建议性）。
- `scripts/selftest.py` — 25 项合成正向、边界和对抗性回归测试。
- `scripts/build_result.py` — 从 case.json 提取 output_contract 并组装校验 result.json。
- `references/rules-config.md` — rules.json 完整字段说明与示例（含 skip_rows/footer_pattern/sheet）。
- `references/fault-taxonomy.md` — 存储/编码故障分类、判定线索与安全修复策略。
- `references/runtime-contract.md` — 输入输出布局、result.json 与评分关注点对照。
- `examples/` — 最小调用示例（合成数据，**仅为接口示意，非正式案例**）：输入、数据字典、rules.json、调用命令、示意输出。

## 最小示例（示意）

```
python $SKILL/scripts/profile_table.py --input $SKILL/examples/example_raw.csv --out /tmp/profile.json
python $SKILL/scripts/draft_rules.py --dictionary $SKILL/examples/example_dictionary.md \
    --input $SKILL/examples/example_raw.csv --profile /tmp/profile.json --out /tmp/rules_draft.json
python $SKILL/scripts/clean_table.py --input $SKILL/examples/example_raw.csv \
    --rules $SKILL/examples/example_rules.json --outdir /tmp/clean_demo --case-id EXAMPLE-DEMO
python $SKILL/scripts/check_consistency.py --cleaned /tmp/clean_demo/cleaned.csv \
    --changelog /tmp/clean_demo/change_log.jsonl --qcreport /tmp/clean_demo/qc_report.json \
    --input $SKILL/examples/example_raw.csv --rules $SKILL/examples/example_rules.json
python $SKILL/scripts/verify_replay.py --input $SKILL/examples/example_raw.csv \
    --rules $SKILL/examples/example_rules.json --outdir /tmp/clean_demo
python $SKILL/scripts/selftest.py
```

示意输入与输出见 `examples/`（其中数值为演示用合成数据，不代表正式案例答案）。
