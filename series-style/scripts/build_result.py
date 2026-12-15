#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_result.py — 从 case.json 提取 output_contract 并组装校验 result.json。

三种模式:
  打印契约:   python build_result.py --case /input/case.json --show-contract
  组装结果:   python build_result.py --case /input/case.json --values VALUES.json --out /app/output/result.json
  自动预填:   python build_result.py --case /input/case.json --auto --outdir /app/output \
              [--values VALUES.json] --out /app/output/result.json

--auto 从 outdir 的 manifest/审计产物预填 figures、配置文件路径与 status，
再叠加 --values 的手写字段；契约声明而缺失的字段会被列出，便于补齐。

VALUES.json 由调用者按 output_contract 逐字段填写真实值。脚本保证:
  - result.json 含 case_id;
  - output_contract 声明的每个字段都存在且不是占位符;
  - status ∈ {success, partial, failed}（若契约声明了 status 字段）。
退出码: 0 成功; 1 参数/文件错误; 2 契约字段缺失或为占位符。
仅依赖 Python 标准库 (>=3.8)。
"""
import argparse
import json
import sys
from pathlib import Path

PLACEHOLDERS = {"", "todo", "tbd", "placeholder", "example", "示例", "n/a", "none", "null", "?"}


def find_contract(obj):
    """在 case.json 中递归寻找 output_contract。"""
    if isinstance(obj, dict):
        for key in ("output_contract", "outputContract"):
            if key in obj:
                return obj[key]
        for v in obj.values():
            found = find_contract(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_contract(v)
            if found is not None:
                return found
    return None


def contract_fields(contract):
    """把契约统一为 {field_name: spec}。契约可能是 dict 或 list。"""
    if isinstance(contract, dict):
        if "fields" in contract and isinstance(contract["fields"], (dict, list)):
            return contract_fields(contract["fields"])
        return contract
    if isinstance(contract, list):
        out = {}
        for item in contract:
            if isinstance(item, str):
                out[item] = {}
            elif isinstance(item, dict) and "name" in item:
                out[item["name"]] = item
        return out
    return {}


def find_case_id(case):
    for key in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and key in case and isinstance(case[key], (str, int)):
            return case[key]
    if isinstance(case, dict):
        for v in case.values():
            if isinstance(v, (dict, list)):
                cid = find_case_id(v)
                if cid is not None:
                    return cid
    if isinstance(case, list):
        for v in case:
            cid = find_case_id(v)
            if cid is not None:
                return cid
    return None


def is_placeholder(value):
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in PLACEHOLDERS
    return False


def auto_values(outdir):
    """从交付目录的产物预填 result 字段（仅真实存在的文件）。"""
    root = Path(outdir)
    values = {"status": "success", "figures": [], "limitations": []}
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for figure in manifest.get("figures", []):
            entry = {"id": figure.get("id"), "svg": figure.get("svg"), "status": figure.get("status")}
            preview = figure.get("preview") or {}
            if preview.get("path"):
                entry["png"] = preview["path"]
            values["figures"].append(entry)
        values["status"] = manifest.get("status", values["status"])
        values["limitations"] = list(manifest.get("limitations", []))
        values["manifest"] = "manifest.json"
    audit_path = root / "series_audit.json"
    if audit_path.is_file():
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        values["series_audit"] = "series_audit.json"
        if audit.get("status") != "pass":
            values["status"] = "partial"
        if audit.get("failures"):
            values["limitations"] = sorted(set(values["limitations"]) | set(audit["failures"]))
    for key, name in (("style_config", "style_config.json"), ("asset_map", "asset_map.json"),
                      ("content_ledger", "content_ledger.json"), ("generation_log", "generation_log.json"),
                      ("render_log", "render_log.json"), ("input_inventory", "input_inventory.json")):
        if (root / name).is_file():
            values[key] = name
    if values["status"] != "success" and not values["limitations"]:
        values["limitations"] = ["see manifest.json / series_audit.json"]
    return values


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--values")
    ap.add_argument("--out")
    ap.add_argument("--outdir")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--show-contract", action="store_true")
    args = ap.parse_args()

    try:
        with open(args.case, encoding="utf-8-sig") as fh:
            case = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load case.json: {exc}", file=sys.stderr)
        return 1

    contract = find_contract(case)
    case_id = find_case_id(case)

    if args.show_contract:
        print(json.dumps({"case_id": case_id, "output_contract": contract},
                         ensure_ascii=False, indent=2))
        return 0

    if not args.out or (not args.auto and not args.values):
        print("ERROR: --out and (--values or --auto) are required unless --show-contract", file=sys.stderr)
        return 1

    values = {}
    if args.auto:
        if not args.outdir:
            print("ERROR: --auto requires --outdir", file=sys.stderr)
            return 1
        try:
            values = auto_values(args.outdir)
        except Exception as exc:
            print(f"ERROR: auto values failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    if args.values:
        try:
            with open(args.values, encoding="utf-8-sig") as fh:
                manual = json.load(fh)
            values.update(manual)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: cannot load values file: {exc}", file=sys.stderr)
            return 1

    result = dict(values)
    if case_id is not None:
        result["case_id"] = case_id
    elif "case_id" not in result:
        print("ERROR: no case_id found in case.json and none provided in values", file=sys.stderr)
        return 2

    fields = contract_fields(contract) if contract is not None else {}
    missing, placeholder = [], []
    for name in fields:
        if name not in result:
            missing.append(name)
        elif is_placeholder(result[name]):
            placeholder.append(name)
    if "status" in result and result["status"] not in ("success", "partial", "failed"):
        print(f"ERROR: status must be success|partial|failed, got {result['status']!r}", file=sys.stderr)
        return 2
    if result.get("status") == "partial" and not result.get("limitations") and not result.get("uncertainty"):
        print("ERROR: partial result must state its limits (limitations or uncertainty field)", file=sys.stderr)
        return 2

    if missing or placeholder:
        if missing:
            print("ERROR: contract fields missing: " + ", ".join(sorted(missing)), file=sys.stderr)
        if placeholder:
            print("ERROR: contract fields still placeholders: " + ", ".join(sorted(placeholder)), file=sys.stderr)
        return 2

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    print(f"OK result.json -> {args.out} (case_id={result['case_id']}, contract fields={len(fields)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
