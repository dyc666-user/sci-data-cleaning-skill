# 最小调用示例（合成演示数据，非正式案例）

> **声明**：本目录所有数据均为接口演示用的合成数据，注入的故障（乱码、哨兵值 `-999`、千分位、全角数字、近似重复键 `s-01 `、超范围值 105.2、无法解析值 `~5.2`）是人工构造的。**不是**组织方的 3 个正式案例，其输出**不代表**任何正式案例结果或评测成绩。

## 文件

- `example_raw.csv` — 合成输入：4 列 7 行，含上述注入故障；`batch_note` 列含 UTF-8 被 GBK 误读的可逆乱码（"对照组别""加样重复"，其中第 3 行的乱码实际由 latin-1 路径生成，用于演示修复失败时的诚实回退）。
- `example_rules.json` — 对应的清洗规则（演示配置，格式见 `../references/rules-config.md`）。
- `example_dictionary.md` — 合成数据字典，演示 `draft_rules.py` 如何把字典翻译成规则草稿。
- `expected_output/` — 真实运行的示意输出：profile、rules_draft、cleaned、change_log、qc_report（含 field_issue_list）、row_lineage、rules_snapshot、run_log、replay_check 和 result。所有记录均为合成示例；`qc_missing.svg` 为运行时生成的确定性图，不随包提交。

## 调用方式

```bash
SKILL=/skills/weekly-skill   # 或本目录上一级
python $SKILL/scripts/profile_table.py --input example_raw.csv --out /tmp/profile.json
python $SKILL/scripts/draft_rules.py --dictionary example_dictionary.md --input example_raw.csv --profile /tmp/profile.json --out /tmp/rules_draft.json
python $SKILL/scripts/clean_table.py --input example_raw.csv --rules example_rules.json \
    --outdir /tmp/clean_demo --case-id EXAMPLE-DEMO
python $SKILL/scripts/check_consistency.py --cleaned /tmp/clean_demo/cleaned.csv \
    --changelog /tmp/clean_demo/change_log.jsonl --qcreport /tmp/clean_demo/qc_report.json \
    --input example_raw.csv --rules example_rules.json
python $SKILL/scripts/verify_replay.py --input example_raw.csv --rules example_rules.json --outdir /tmp/clean_demo
python $SKILL/scripts/selftest.py
```

预期：profile 推荐 `utf-8-sig`；draft_rules 产出 4 个字段的规则草稿、`record_id_column=sample_id`、`range_basis=pre_conversion`，并把"单位换算因子、乱码模式、字典未覆盖列"列入 `_draft.todo`；清洗 7→7 行、15 条变更/标记（含 1 条重复组字段冲突）；一致性和独立回放均退出 0。selftest 为 25 项合成回归测试（含 xlsx、脚注行、字典草稿、跨表键、字段清单/图、默认路径回归）。

## 输出解读（示意）

- `batch_note` 第 2、4 行乱码被修复为"对照组别"；第 3 行（latin-1 型乱码）按 `utf8_via_gbk` 修复失败，**自动回退为 flag 并保留原值**——这是设计行为：修复失败绝不产生看似正常的新值。
- `-999` 归一为空（缺失），未填补；真值 `0` 保留。
- `1,024.5` 去千分位后按规则 ×1000 换算为 µg/L，原值留在 `concentration_ugL__raw`。
- `105.2` 超 QC 范围 [0,100]：保留原值并 flag。
- `s-01 ` 与 `S-01` 键归一后判为重复：默认 `flag_only`，两行都保留；yield 不一致另记 `dedup_conflict`，不静默裁决。
- `row_lineage.json` 将每个输出行映射到原始行；qc 的 SHA256 覆盖输入、规则、结果、日志和 lineage。
