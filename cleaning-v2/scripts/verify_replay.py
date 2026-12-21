#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Replay a cleaning run from original input + rules and compare final artifacts.

Usage: python verify_replay.py --input RAW --rules RULES --outdir CLEAN_DIR
Exit: 0 exact replay; 1 execution/input error; 2 mismatch.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalized_qc(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    value.pop("generated_utc", None)
    value.pop("input_file", None)  # path spelling is not identity; input_sha256 is compared
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--rules", required=True)
    parser.add_argument("--outdir", required=True)
    args = parser.parse_args()
    outdir = Path(args.outdir)
    report = {"status": "failed", "input": args.input, "rules": args.rules, "outdir": str(outdir)}
    try:
        qc = json.loads((outdir / "qc_report.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="cleaning_replay_") as temp:
            replay = Path(temp) / "out"
            proc = subprocess.run([sys.executable, str(Path(__file__).with_name("clean_table.py")),
                                   "--input", args.input, "--rules", args.rules,
                                   "--outdir", str(replay), "--case-id", str(qc.get("case_id"))],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            if proc.returncode != 0:
                report["error"] = proc.stderr.strip() or proc.stdout.strip()
                (outdir / "replay_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"ERROR replay execution: {report['error']}", file=sys.stderr)
                return 1
            mismatches = []
            for name in ("cleaned.csv", "change_log.jsonl", "row_lineage.json", "qc_missing.svg"):
                expected, actual = replay / name, outdir / name
                if expected.exists() or actual.exists():
                    if not (expected.exists() and actual.exists()) or expected.read_bytes() != actual.read_bytes():
                        mismatches.append({"artifact": name,
                                           "expected_sha256": digest(expected) if expected.exists() else None,
                                           "actual_sha256": digest(actual) if actual.exists() else None})
            if normalized_qc(replay / "qc_report.json") != normalized_qc(outdir / "qc_report.json"):
                mismatches.append({"artifact": "qc_report.json", "comparison": "canonical JSON excluding generated_utc"})
            report["status"] = "pass" if not mismatches else "fail"
            report["mismatches"] = mismatches
            report["compared"] = ["cleaned.csv", "change_log.jsonl", "row_lineage.json", "qc_missing.svg", "qc_report.json"]
        (outdir / "replay_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if mismatches:
            print(f"REPLAY MISMATCH: {len(mismatches)} artifacts", file=sys.stderr)
            return 2
        print("OK exact replay: cleaned.csv, change_log.jsonl and normalized qc_report.json match")
        return 0
    except (OSError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "replay_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ERROR replay: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
