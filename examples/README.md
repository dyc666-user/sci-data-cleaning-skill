# 最小调用示例（合成演示数据，非正式案例）

> **声明**：本目录所有数据均为接口演示用的合成数据，注入的故障（乱码、哨兵值 `-999`、千分位、全角数字、近似重复键 `s-01 `、超范围值 105.2、无法解析值 `~5.2`）是人工构造的。**不是**组织方的 3 个正式案例，其输出**不代表**任何正式案例结果或评测成绩。

## 文件

- `example_raw.csv` — 合成输入：4 列 7 行，含上述注入故障；`batch_note` 列含 UTF-8 被 GBK 误读的可逆乱码（"对照组别""加样重复"，其中第 3 行的乱码实际由 latin-1 路径生成，用于演示修复失败时的诚实回退）。
- `example_rules.json` — 对应的清洗规则（演示配置，格式见 `../references/rules-config.md`）。
- `expected_output/` — 在本 Skill 脚本下真实运行得到的示意输出：`example_profile.json`、`cleaned.csv`、`change_log.jsonl`、`qc_report.json`、`qc_report.md`、`result.json`（其 `result.json` 的 output_contract 来自模拟 case.json，非正式契约）。

## 调用方式

```bash
SKILL=/skills/weekly-skill   # 或本目录上一级
python $SKILL/scripts/profile_table.py --input example_raw.csv --out /tmp/profile.json
python $SKILL/scripts/clean_table.py --input example_raw.csv --rules example_rules.json \
    --outdir /tmp/clean_demo --case-id EXAMPLE-DEMO
python $SKILL/scripts/check_consistency.py --cleaned /tmp/clean_demo/cleaned.csv \
    --changelog /tmp/clean_demo/change_log.jsonl --qcreport /tmp/clean_demo/qc_report.json
```

预期：profile 报 `encoding=utf-8`；清洗 7→7 行、14 条变更/标记；一致性自检退出码 0。

## 输出解读（示意）

- `batch_note` 第 2、4 行乱码被修复为"对照组别"；第 3 行（latin-1 型乱码）按 `utf8_via_gbk` 修复失败，**自动回退为 flag 并保留原值**——这是设计行为：修复失败绝不产生看似正常的新值。
- `-999` 归一为空（缺失），未填补；真值 `0` 保留。
- `1,024.5` 去千分位后按规则 ×1000 换算为 µg/L，原值留在 `concentration_ugL__raw`。
- `105.2` 超 QC 范围 [0,100]：保留原值并 flag。
- `s-01 ` 与 `S-01` 键归一后判为重复：默认 `flag_only`，两行都保留并记录。
