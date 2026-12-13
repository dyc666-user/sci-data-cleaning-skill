# rules.json 配置说明

`clean_table.py` 的全部行为由 rules.json 决定；未声明的动作不会执行。规则只能来自任务材料（清洗工单、数据字典、单位/QC 规则）或材料允许的默认安全动作（flag）。每个字段不确定时选 `flag`。

## 顶层字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `encoding` | string | `"auto"` | 输入编码。`auto` 按 utf-8-sig→utf-8→gb18030→big5→latin-1 顺序尝试；画像工具给出建议后以工单/证据定夺。 |
| `delimiter` | string | `"auto"` | `","`、`"\t"`、`";"`、`"|"` 或 `auto`（按出现频次）。 |
| `header_row` | int | `0` | 表头所在行（0-based）。 |
| `sentinels` | string[] | `[]` | 全局哨兵缺失值字面量，如 `["-999", "N/A", "--"]`。命中即归一为空并记录。 |
| `keep_raw_columns` | bool | `true` | 发生单位换算时保留 `列名__raw` 原值列（可逆性证据）。 |
| `columns` | object | `{}` | 逐列规则，键为**原始表头名**。 |
| `dedup` | object | `{}` | 重复记录规则，见下。 |

## columns 逐列规则

| 字段 | 类型 | 说明 |
|---|---|---|
| `rename` | string | 输出列名（如把仪器缩写恢复为字典全称）。 |
| `type` | `"number"` / `"string"` | number 列做数值规范化与 QC。 |
| `sentinels` | string[] | 该列追加的哨兵值（与全局哨兵取并集）。 |
| `fullwidth_digits` | bool | 全角数字/标点转半角（０-９．，％－＋）。 |
| `thousands_sep` | bool | 去除千分位分隔符（`,`、空格、窄空格），仅在符合 `1,234.56` 模式时生效。 |
| `decimal_comma` | bool | `1,5` 形式的小数逗号转小数点（仅当整值匹配 `^\d+,\d+$`，避免误伤千分位）。 |
| `mojibake_repair` | string | 乱码修复模式：`utf8_via_latin1`（UTF-8 被当 latin-1 读）、`utf8_via_gbk`（UTF-8 被当 GBK 读）、`gbk_via_latin1`。仅对声明列执行；修复失败自动回退为 flag 并保留原值。 |
| `unit_from` / `unit_to` | string | 单位换算的来源/目标单位（记录用，如 `mg/L`→`µg/mL`）。 |
| `unit_factor` | number/string | 换算因子，Decimal 精确计算；换算记录写入变更日志。不声明则不换算。 |
| `sig_digits` | int | 换算后有效位数；不声明则保留完整精度。 |
| `range` | `[lo, hi]` | QC 物理/合理范围（`null` 表示开口）。超范围默认 flag 保留原值，不剔除不盖帽。 |

## dedup 重复记录规则

```json
"dedup": {"keys": ["sample_id"], "action": "flag_only"}
```

- `keys`：工单/字典声明的真实主键列（原始或重命名后的列名均可）。
- `action`：`flag_only`（默认，标记重复组并全部保留）或 `drop_duplicates`（保留首条、删除其余并逐条记录）。**仅在工单明确要求去重时使用 `drop_duplicates`。**
- 键匹配前做去空格与大小写归一（处理 `S-01` / `s-01 ` 类近似重复）。

## 完整示例（对应 examples/ 合成样例）

```json
{
  "encoding": "auto",
  "delimiter": "auto",
  "sentinels": ["-999", "N/A"],
  "keep_raw_columns": true,
  "columns": {
    "conc_mgL": {
      "rename": "concentration_ugL",
      "type": "number",
      "unit_from": "mg/L",
      "unit_to": "µg/L",
      "unit_factor": 1000,
      "thousands_sep": true
    },
    "yield_pct": {"rename": "yield_percent", "type": "number", "range": [0, 100], "fullwidth_digits": true},
    "batch_note": {"mojibake_repair": "utf8_via_gbk"}
  },
  "dedup": {"keys": ["sample_id"], "action": "flag_only"}
}
```

## 禁止事项（引擎不会执行，配置也不要写）

- 任何形式的缺失值填补（均值/中位数/插值/模型/填 0）——引擎不支持，任务明令禁止。
- 静默删除行或列；所有删除（仅 `drop_duplicates`）逐条记录。
- 无工单依据的单位猜测换算。
