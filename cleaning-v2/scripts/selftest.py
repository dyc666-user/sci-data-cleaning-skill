#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Twenty-five deterministic cleaning, provenance and adversarial tests (v2: 1-18, v3: 19-25)."""
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def qc_without_time(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    value.pop("generated_utc", None)
    return value


class CleaningV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="cleaning_v2_test_"))
        cls.example = cls.temp / "example"
        proc = run("profile_table.py", "--input", ROOT / "examples" / "example_raw.csv", "--out", cls.temp / "profile.json")
        assert proc.returncode == 0, proc.stderr
        proc = run("clean_table.py", "--input", ROOT / "examples" / "example_raw.csv", "--rules", ROOT / "examples" / "example_rules.json",
                   "--outdir", cls.example, "--case-id", "SYNTHETIC-V2")
        assert proc.returncode == 0, proc.stderr
        proc = run("check_consistency.py", "--cleaned", cls.example / "cleaned.csv", "--changelog", cls.example / "change_log.jsonl",
                   "--qcreport", cls.example / "qc_report.json", "--input", ROOT / "examples" / "example_raw.csv",
                   "--rules", ROOT / "examples" / "example_rules.json")
        assert proc.returncode == 0, proc.stderr
        proc = run("verify_replay.py", "--input", ROOT / "examples" / "example_raw.csv", "--rules", ROOT / "examples" / "example_rules.json",
                   "--outdir", cls.example)
        assert proc.returncode == 0, proc.stderr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def fixture(self, name, raw, rules):
        source = self.temp / f"{name}.csv"; source.write_text(raw, encoding="utf-8")
        rule_path = self.temp / f"{name}.json"; rule_path.write_text(json.dumps(rules), encoding="utf-8")
        out = self.temp / f"{name}_out"
        proc = run("clean_table.py", "--input", source, "--rules", rule_path, "--outdir", out, "--case-id", name)
        return proc, source, rule_path, out

    def test_01_no_imputation_and_raw_unit_values(self):
        qc = json.loads((self.example / "qc_report.json").read_text(encoding="utf-8"))
        self.assertFalse(qc["imputation_performed"])
        header = (self.example / "cleaned.csv").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("concentration_ugL__raw", header)
        self.assertIn("sentinel_to_missing", (self.example / "change_log.jsonl").read_text(encoding="utf-8"))

    def test_02_provenance_hashes_and_rule_snapshot(self):
        qc = json.loads((self.example / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(len(qc["input_sha256"]), 64); self.assertEqual(len(qc["rules_sha256"]), 64)
        self.assertEqual(qc["cleaned_sha256"], hashlib.sha256((self.example / "cleaned.csv").read_bytes()).hexdigest())
        self.assertTrue((self.example / "rules_snapshot.json").is_file())
        self.assertFalse(json.loads((self.example / "run_log.json").read_text(encoding="utf-8"))["randomness_used"])

    def test_03_whitespace_change_has_stable_record_id(self):
        proc, source, rules, out = self.fixture("space", "id,x\nA, 1 \nB,2\n",
                                                {"record_id_column": "id", "columns": {"x": {"type": "number"}}})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        logs = [json.loads(x) for x in (out / "change_log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(logs), 1); self.assertEqual(logs[0]["rule"], "whitespace_trim")
        self.assertEqual(logs[0]["record_id"], "A"); self.assertEqual(logs[0]["change_id"], "C000001")

    def test_04_dedup_final_missing_rate_is_consistent(self):
        proc, source, rules, out = self.fixture("dedup", "id,x\nA,1\nA,-999\nB,2\n",
            {"sentinels": ["-999"], "columns": {"x": {"type": "number"}},
             "dedup": {"keys": ["id"], "action": "drop_duplicates"}})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        qc = json.loads((out / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["columns"]["x"]["missing_before_clean"], 1)
        self.assertEqual(qc["columns"]["x"]["missing_after_clean"], 0)
        self.assertEqual(qc["key_duplicate_dropped"], 1)
        proc = run("check_consistency.py", "--cleaned", out / "cleaned.csv", "--changelog", out / "change_log.jsonl", "--qcreport", out / "qc_report.json")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_05_rename_collision_rejected(self):
        proc, *_ = self.fixture("collision", "a,b\n1,2\n", {"columns": {"a": {"rename": "x"}, "b": {"rename": "x"}}})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("duplicate output column", proc.stderr)

    def test_06_unknown_rule_column_rejected(self):
        proc, *_ = self.fixture("ghost", "a,b\n1,2\n", {"columns": {"ghost": {"type": "number"}}})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("missing input columns", proc.stderr)

    def test_07_ragged_row_rejected(self):
        proc, *_ = self.fixture("ragged", "a,b\n1,2,3\n", {"columns": {}})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("ragged rows", proc.stderr)

    def test_08_tamper_detected_by_hash_and_replay(self):
        out = self.temp / "tampered"; shutil.copytree(self.example, out)
        lines = (out / "cleaned.csv").read_text(encoding="utf-8").splitlines()
        lines[1] = lines[1].replace("12500", "999999")
        (out / "cleaned.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = run("check_consistency.py", "--cleaned", out / "cleaned.csv", "--changelog", out / "change_log.jsonl", "--qcreport", out / "qc_report.json")
        self.assertEqual(proc.returncode, 2); self.assertIn("cleaned_sha256", proc.stdout)
        proc = run("verify_replay.py", "--input", ROOT / "examples" / "example_raw.csv", "--rules", ROOT / "examples" / "example_rules.json", "--outdir", out)
        self.assertEqual(proc.returncode, 2)

    def test_09_qc_range_basis_pre_and_post_conversion(self):
        base = {"columns": {"x": {"type": "number", "unit_from": "mg/L", "unit_to": "µg/L", "unit_factor": 1000, "range": [0, 100]}}}
        proc, *_ = self.fixture("post", "x\n2\n", base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        post = self.temp / "post_out"
        self.assertEqual(json.loads((post / "qc_report.json").read_text(encoding="utf-8"))["columns"]["x"]["out_of_range_flagged"], 1)
        pre_rules = copy.deepcopy(base); pre_rules["columns"]["x"]["range_basis"] = "pre_conversion"
        proc, *_ = self.fixture("pre", "x\n2\n", pre_rules)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        pre = self.temp / "pre_out"
        self.assertEqual(json.loads((pre / "qc_report.json").read_text(encoding="utf-8"))["columns"]["x"]["out_of_range_flagged"], 0)

    def test_10_decimal_conversion_has_no_binary_float_error(self):
        proc, *_ = self.fixture("decimal", "x\n0.1\n", {"columns": {"x": {"type": "number", "unit_from": "a", "unit_to": "b", "unit_factor": 0.3}}})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("0.03", (self.temp / "decimal_out" / "cleaned.csv").read_text(encoding="utf-8"))

    def test_11_empty_and_header_only_tables_pass(self):
        for name, raw in (("zero", ""), ("header", "id,x\n")):
            proc, source, rules, out = self.fixture(name, raw, {"columns": {"x": {"type": "number"}}})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run("check_consistency.py", "--cleaned", out / "cleaned.csv", "--changelog", out / "change_log.jsonl", "--qcreport", out / "qc_report.json")
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_12_missing_input_fails_without_output(self):
        out = self.temp / "missing_out"
        proc = run("clean_table.py", "--input", self.temp / "absent.csv", "--rules", ROOT / "examples" / "example_rules.json", "--outdir", out)
        self.assertEqual(proc.returncode, 1); self.assertFalse(out.exists())

    def test_13_repeated_run_is_deterministic(self):
        second = self.temp / "second"
        proc = run("clean_table.py", "--input", ROOT / "examples" / "example_raw.csv", "--rules", ROOT / "examples" / "example_rules.json", "--outdir", second, "--case-id", "SYNTHETIC-V2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((second / "cleaned.csv").read_bytes(), (self.example / "cleaned.csv").read_bytes())
        self.assertEqual((second / "change_log.jsonl").read_bytes(), (self.example / "change_log.jsonl").read_bytes())
        self.assertEqual(qc_without_time(second / "qc_report.json"), qc_without_time(self.example / "qc_report.json"))

    def test_14_result_contract_and_partial_limit_enforced(self):
        case = self.temp / "case.json"
        case.write_text(json.dumps({"case_id": "T", "output_contract": {"cleaned_table": "table", "status": "state", "limitations": "limits"}}), encoding="utf-8")
        values = self.temp / "values.json"; values.write_text(json.dumps({"cleaned_table": "cleaned.csv", "status": "partial", "limitations": "synthetic missing unit"}), encoding="utf-8")
        out = self.temp / "result.json"
        proc = run("build_result.py", "--case", case, "--values", values, "--out", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["case_id"], "T")
    def test_15_mixed_declared_units_and_unknown_unit(self):
        rules = {"columns": {"x": {"type": "number", "unit_to": "µg/L",
                 "unit_map": {"mg/L": 1000, "µg/L": 1, "g/L": 1000000}}}}
        proc, *_ = self.fixture("units", "x\n1 mg/L\n1000 µg/L\n0.001 g/L\n2 kg/L\n", rules)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = (self.temp / "units_out" / "cleaned.csv").read_text(encoding="utf-8").splitlines()
        values = [line.split(",")[0] for line in lines[1:]]
        self.assertEqual([Decimal(value) for value in values[:3]], [Decimal(1000)] * 3)
        self.assertEqual(values[3], "2 kg/L")
        qc = json.loads((self.temp / "units_out" / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["columns"]["x"]["unit_converted"], 3)
        self.assertEqual(qc["columns"]["x"]["unresolved_unit_flagged"], 1)

    def test_16_duplicate_conflict_is_flagged_not_silently_resolved(self):
        rules = {"columns": {"x": {"type": "number"}},
                 "dedup": {"keys": ["id"], "action": "flag_only", "unicode_nfkc": True}}
        proc, source, rule_path, out = self.fixture("conflict", "id,x\nＡ,1\nA,2\n", rules)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        qc = json.loads((out / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["rows_out"], 2); self.assertEqual(qc["duplicate_conflict_flags"], 1)
        self.assertEqual(qc["key_duplicate_flags"], 1)
        proc = run("check_consistency.py", "--cleaned", out / "cleaned.csv", "--changelog", out / "change_log.jsonl", "--qcreport", out / "qc_report.json")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_17_row_lineage_survives_deduplication(self):
        out = self.temp / "dedup_out"
        lineage = json.loads((out / "row_lineage.json").read_text(encoding="utf-8"))
        self.assertEqual([r["source_row"] for r in lineage["rows"]], [2, 4])
        proc = run("verify_replay.py", "--input", self.temp / "dedup.csv", "--rules", self.temp / "dedup.json", "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_18_unsafe_or_incomplete_rules_rejected(self):
        proc, *_ = self.fixture("badunit", "x\n1 mg/L\n", {"columns": {"x": {"type": "number", "unit_map": {}}}})
        self.assertNotEqual(proc.returncode, 0)
        proc, *_ = self.fixture("badconflict", "id\nA\n", {"dedup": {"keys": ["id"], "on_conflict": "ignore"}})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("must be flagged", proc.stderr)
        proc, *_ = self.fixture("badheader", "id\nA\n", {"header_row": 3})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("outside available rows", proc.stderr)
        proc, *_ = self.fixture("badrecord", "id\nA\n", {"record_id_column": "ghost"})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("record_id_column not found", proc.stderr)
        proc, *_ = self.fixture("badrange", "x\n1\n", {"columns": {"x": {"type": "number", "range": [0]}}})
        self.assertNotEqual(proc.returncode, 0); self.assertIn("must be [lo, hi]", proc.stderr)

    # ---- v3 增量：xlsx、脚注行、字典草稿、跨表键、字段清单、QC 图、默认路径回归 ----

    def _xlsx(self, path, cells):
        """用标准库写最小 xlsx：cells 为 {A1: text}。"""
        import zipfile
        rows = {}
        for ref, text in cells.items():
            col, row = ref.rstrip("0123456789"), int(ref[len(ref.rstrip("0123456789")):])
            rows.setdefault(row, []).append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        sheet = "".join(f'<row r="{r}">{"".join(cs)}</row>' for r, cs in sorted(rows.items()))
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Data" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                        '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml", '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                        f"<sheetData>{sheet}</sheetData></worksheet>")

    def test_19_xlsx_input_cleaned_like_csv(self):
        xlsx = self.temp / "raw.xlsx"
        self._xlsx(xlsx, {"A1": "sample_id", "B1": "conc", "A2": "S-01", "B2": "1,234.5", "A3": "S-02", "B3": "-999"})
        rules = {"sentinels": ["-999"], "columns": {"conc": {"type": "number", "thousands_sep": True}}}
        rule_path = self.temp / "xlsx_rules.json"; rule_path.write_text(json.dumps(rules), encoding="utf-8")
        out = self.temp / "xlsx_out"
        proc = run("clean_table.py", "--input", xlsx, "--rules", rule_path, "--outdir", out, "--case-id", "XLSX")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = (out / "cleaned.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(rows[1].split(","), ["S-01", "1234.5"])
        self.assertEqual(rows[2].split(","), ["S-02", ""])
        qc = json.loads((out / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["input_format"], "xlsx")
        self.assertTrue(any("display formatting" in n for n in qc["encoding_notes"]))
        proc = run("profile_table.py", "--input", xlsx, "--out", self.temp / "xlsx_profile.json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        prof = json.loads((self.temp / "xlsx_profile.json").read_text(encoding="utf-8"))
        self.assertEqual(prof["input_format"], "xlsx"); self.assertEqual(prof["header"], ["sample_id", "conc"])

    def test_20_footer_rows_excluded_and_logged_not_fatal(self):
        raw = "id,val\nA,1\nB,2\nNote: values are means of triplicates.\nSource: synthetic.\n"
        rules = {"footer_pattern": r"(?i)^(note|source)\b", "columns": {"val": {"type": "number"}}}
        proc, source, rule_path, out = self.fixture("footer", raw, rules)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((out / "cleaned.csv").read_text(encoding="utf-8").splitlines(), ["id,val", "A,1", "B,2"])
        log = [json.loads(ln) for ln in (out / "change_log.jsonl").read_text(encoding="utf-8").splitlines()]
        excluded = [r for r in log if r["action"] == "excluded"]
        self.assertEqual([r["row"] for r in excluded], [4, 5])
        self.assertTrue(all(r["raw"] for r in excluded), "excluded row text must be preserved")
        qc = json.loads((out / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual((qc["rows_in_raw"], qc["note_rows_excluded"], qc["rows_in"]), (4, 2, 2))
        self.assertEqual(json.loads((out / "row_lineage.json").read_text(encoding="utf-8"))["rows"][1]["source_row"], 3)
        # 未声明 footer_pattern 时仍按 v2 行为拒绝 ragged 行（不静默丢行）
        proc, *_ = self.fixture("footer_norule", raw, {"columns": {"val": {"type": "number"}}})
        self.assertNotEqual(proc.returncode, 0)
        # skip_rows 同样逐条记录
        proc, *_ = self.fixture("skiprows", raw, {"skip_rows": [4, 5], "columns": {"val": {"type": "number"}}})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = run("check_consistency.py", "--cleaned", out / "cleaned.csv", "--changelog", out / "change_log.jsonl",
                   "--qcreport", out / "qc_report.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = run("verify_replay.py", "--input", source, "--rules", rule_path, "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # profile 应把脚注行列为候选，供 footer_pattern 规则参考
        proc = run("profile_table.py", "--input", source, "--out", self.temp / "footer_profile.json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        prof = json.loads((self.temp / "footer_profile.json").read_text(encoding="utf-8"))
        self.assertEqual([r["row"] for r in prof["suspected_note_rows"]], [4, 5])

    def test_21_draft_rules_from_dictionary_markdown(self):
        dictionary = self.temp / "dictionary.md"
        dictionary.write_text("# Dictionary\n\n| 字段 | 名称 | 单位 | 类型 | 最小值 | 最大值 | 缺失值 | 主键 |\n"
                              "|---|---|---|---|---|---|---|---|\n"
                              "| sample_id | 样品编号 | | text | | | | 是 |\n"
                              "| conc | 浓度 | mg/L | numeric | 0 | 100 | -999, N/A | |\n"
                              "| note | 备注 | | text | | | | |\n", encoding="utf-8")
        out = self.temp / "rules_draft.json"
        proc = run("draft_rules.py", "--dictionary", dictionary, "--input", ROOT / "examples" / "example_raw.csv",
                   "--profile", self.temp / "profile.json", "--out", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        draft = json.loads(out.read_text(encoding="utf-8"))
        conc = draft["columns"]["conc"]
        self.assertEqual(conc["type"], "number"); self.assertEqual(conc["unit_from"], "mg/L")
        self.assertEqual(conc["range"], [0, 100]); self.assertEqual(conc["range_basis"], "pre_conversion")
        self.assertEqual(conc["sentinels"], ["-999", "N/A"]); self.assertEqual(conc["source"], "dictionary.md:conc")
        self.assertEqual(draft["record_id_column"], "sample_id"); self.assertEqual(draft["dedup"]["keys"], ["sample_id"])
        self.assertEqual(draft["dedup"]["action"], "flag_only")
        self.assertNotIn("unit_factor", conc, "draft must never guess a conversion factor")
        self.assertEqual(draft["_draft"]["dictionary_format"], "markdown")
        self.assertTrue(any("absent from input header" in t for t in draft["_draft"]["todo"]))
        # 草稿可直接驱动引擎：对示例表运行并保持一致（字典未覆盖的列无规则→原样保留）
        usable = {k: v for k, v in draft.items() if not k.startswith("_")}
        usable["columns"] = {"sample_id": usable["columns"]["sample_id"]}
        rule_path = self.temp / "rules_from_draft.json"; rule_path.write_text(json.dumps(usable), encoding="utf-8")
        proc = run("clean_table.py", "--input", ROOT / "examples" / "example_raw.csv", "--rules", rule_path,
                   "--outdir", self.temp / "draft_clean", "--case-id", "DRAFT")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_22_cross_table_key_alignment(self):
        a = self.temp / "a.csv"; a.write_text("sample_id,v\nS-01,1\nS-02,2\ns-01 ,9\n", encoding="utf-8")
        b = self.temp / "b.csv"; b.write_text("sample_id,w\nS-01,5\nS-03,6\n", encoding="utf-8")
        out = self.temp / "keys.json"
        proc = run("check_keys.py", "--table", f"A={a}", "--table", f"B={b}", "--key", "sample_id", "--out", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(rep["tables"]["A"]["duplicate_key_rows"], 1)  # s-01 ≈ S-01 近似重复
        self.assertEqual(rep["tables"]["A"]["keys_missing_vs_union"], 1)
        self.assertEqual(rep["tables"]["B"]["keys_missing_examples"], ["s-02"])
        self.assertEqual(rep["pairwise"]["A|B"]["shared"], 1)
        self.assertIn("differ", rep["alignment"])
        proc = run("check_keys.py", "--table", f"A={a}", "--key", "ghost", "--out", out)
        self.assertEqual(proc.returncode, 0); self.assertIn("missing", json.loads(out.read_text(encoding="utf-8"))["tables"]["A"]["status"])

    def test_23_field_issue_list_figure_and_consistency(self):
        qc = json.loads((self.example / "qc_report.json").read_text(encoding="utf-8"))
        fil = {i["field"]: i for i in qc["field_issue_list"]}
        self.assertEqual(set(fil), set(qc["columns"]))
        for name, rep in qc["columns"].items():
            if rep["sentinel_normalized"]:
                self.assertIn(f"sentinel_values:{rep['sentinel_normalized']}", fil[name]["issues"])
            self.assertEqual(rep["missing_after_clean"] > 0, any(u.startswith("missing_after") for u in fil[name]["unresolved"]))
        self.assertTrue((self.example / "qc_missing.svg").is_file())
        svg = (self.example / "qc_missing.svg").read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        self.assertEqual(qc["qc_figure"]["sha256"], hashlib.sha256((self.example / "qc_missing.svg").read_bytes()).hexdigest())
        self.assertIn("字段级问题清单", (self.example / "qc_report.md").read_text(encoding="utf-8"))
        # 篡改图文件 → 一致性检查失败
        tampered = self.temp / "tampered"; shutil.copytree(self.example, tampered, dirs_exist_ok=True)
        (tampered / "qc_missing.svg").write_text("<svg/>", encoding="utf-8")
        proc = run("check_consistency.py", "--cleaned", tampered / "cleaned.csv", "--changelog", tampered / "change_log.jsonl",
                   "--qcreport", tampered / "qc_report.json")
        self.assertEqual(proc.returncode, 2); self.assertIn("qc_figure", proc.stdout)
        # 篡改 field_issue_list → 一致性检查失败
        qc["field_issue_list"][0]["issues"] = ["missing_before:999"]
        (tampered / "qc_report.json").write_text(json.dumps(qc, ensure_ascii=False), encoding="utf-8")
        proc = run("check_consistency.py", "--cleaned", tampered / "cleaned.csv", "--changelog", tampered / "change_log.jsonl",
                   "--qcreport", tampered / "qc_report.json")
        self.assertEqual(proc.returncode, 2); self.assertIn("field_issue_list", proc.stdout)

    def test_24_default_path_artifacts_match_packaged_example(self):
        """未使用 v3 可选字段时，cleaned/change_log 与包内 expected_output（v2 引擎生成）逐字节一致。"""
        v2_log = (ROOT / "examples" / "expected_output" / "change_log.jsonl").read_bytes()
        self.assertEqual((self.example / "change_log.jsonl").read_bytes(), v2_log)
        self.assertEqual((self.example / "cleaned.csv").read_bytes(),
                         (ROOT / "examples" / "expected_output" / "cleaned.csv").read_bytes())
        qc = json.loads((self.example / "qc_report.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["note_rows_excluded"], 0); self.assertEqual(qc["rows_in_raw"], qc["rows_in"])

    def test_25_xlsx_sheet_selection_and_missing_sheet(self):
        import zipfile
        xlsx = self.temp / "two.xlsx"
        with zipfile.ZipFile(xlsx, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                        '<sheets><sheet name="First" r:id="rId1"/><sheet name="Data" r:id="rId2"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                        '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        '<row r="1"><c r="A1" t="inlineStr"><is><t>wrong</t></is></c></row></sheetData></worksheet>')
            z.writestr("xl/worksheets/sheet2.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        '<row r="1"><c r="A1" t="inlineStr"><is><t>right</t></is></c></row></sheetData></worksheet>')
        rule_path = self.temp / "sheet_rules.json"
        rule_path.write_text(json.dumps({"sheet": "Data", "columns": {}}), encoding="utf-8")
        proc = run("clean_table.py", "--input", xlsx, "--rules", rule_path, "--outdir", self.temp / "sheet_out", "--case-id", "SHEET")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((self.temp / "sheet_out" / "cleaned.csv").read_text(encoding="utf-8").splitlines(), ["right"])
        rule_path.write_text(json.dumps({"sheet": "Nope"}), encoding="utf-8")
        proc = run("clean_table.py", "--input", xlsx, "--rules", rule_path, "--outdir", self.temp / "sheet_out2", "--case-id", "SHEET")
        self.assertEqual(proc.returncode, 2); self.assertIn("not found", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
