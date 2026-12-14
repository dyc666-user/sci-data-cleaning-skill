#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Eighteen deterministic cleaning, provenance and adversarial tests."""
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
