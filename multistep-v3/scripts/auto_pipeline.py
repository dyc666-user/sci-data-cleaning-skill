#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command orchestrator: auto plan -> checkpointed pipeline -> contract result.

Runs every stage in an isolated staging directory, archives any previous output,
and only then replaces the public output directory. A previous result.json is
kept in work/archive if the new run fails before producing a usable result.

Usage:
  python auto_pipeline.py --input /input --work /app/work --output /app/output
  python auto_pipeline.py --plan /app/work/pipeline_plan.edit.json \
      --case /input/case.json --task /input/task.md --output /app/output
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
from common import find_case_id, load_json, sha256, utcnow  # noqa: E402


def safe_id(value, limit=60):
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "case")).strip("_")
    return (s[:limit] or "case")


def run_cmd(name, cmd, cwd, log_path, timeout=700):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = utcnow()
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
        code, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        code, stdout, stderr = 1, "", f"{type(exc).__name__}: {exc}"
    log_path.write_text(
        f"name={name}\ncommand={json.dumps([str(x) for x in cmd], ensure_ascii=False)}\n"
        f"cwd={cwd}\nstarted={started}\nexit={code}\n--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}\n",
        encoding="utf-8")
    return code, stdout, stderr


def archive_existing(output, work, tag):
    """Move an existing output directory into work/archive without deleting it."""
    output, work = Path(output), Path(work)
    if not output.exists():
        return None
    if not any(output.iterdir()):
        return None
    # Name the archive after the output being preserved (the previous case), not the new one.
    prev_case = None
    try:
        rp = output / "result.json"
        if rp.is_file():
            prev_case = load_json(rp).get("case_id")
    except Exception:
        prev_case = None
    label = prev_case or tag
    archive_root = work / "archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = archive_root / f"{safe_id(label)}_{stamp}"
    k = 1
    while dest.exists():
        k += 1
        dest = archive_root / f"{safe_id(label)}_{stamp}_{k}"
    shutil.move(str(output), str(dest))
    return dest


def write_minimal_failure(output, case_path, task_path, reason):
    """Structurally valid failed result when planning/pipeline could not produce one."""
    import pandas as pd
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    case = load_json(case_path) if case_path and Path(case_path).is_file() else {}
    case_id = find_case_id(case) if case else None
    # Read contract fields so the failure document still carries the contract keys.
    sys.path.insert(0, str(SCRIPTS))
    from common import extract_contract, find_contract, parse_contract_from_task
    raw = find_contract(case) if case else None
    task_text = Path(task_path).read_text(encoding="utf-8-sig") if task_path and Path(task_path).is_file() else ""
    if raw is None:
        raw = parse_contract_from_task(task_text)
    info = extract_contract(raw)
    result = {
        "case_id": case_id,
        "status": "failed",
        "status_reason": f"failed: {reason}",
        "summary": f"分析未能完成：{reason}。已保留失败状态、原始输入快照与诊断信息，未伪造任何统计结果。",
        "key_findings": [],
        "limitations": [reason, "No analysis artifacts were produced; see logs and pipeline_state.json if present."],
        "uncertainty": [reason],
        "contract": {"mode": info.get("mode"), "field_names": info.get("field_names", []),
                     "total": len(info.get("field_names", [])), "filled": 0,
                     "complete": len(info.get("field_names", [])) == 0,
                     "unresolved": info.get("field_names", []), "schema_meta_leaked": False},
        "contract_complete": len(info.get("field_names", [])) == 0,
        "analysis": {"analyses": [], "status": "failed"},
        "analyses": [],
        "figures": [],
        "artifacts": [],
        "evidence": [],
        "field_evidence": {},
        "verification": {"status": "not_run", "checks": [], "summary": {"total": 0, "passed": 0, "failed": 0, "skipped": 0}},
        "generated_utc": utcnow(),
    }
    for name in info.get("field_names", []):
        result.setdefault(name, None)
    result["output_contract"] = {name: result.get(name) for name in info.get("field_names", [])}
    # Snapshot case/task if they exist.
    orig = output / "original"
    orig.mkdir(exist_ok=True)
    loaded = []
    for src, label in [(case_path, "case.json"), (task_path, "task.md")]:
        if src and Path(src).is_file():
            shutil.copy2(src, orig / label)
            loaded.append({"path": f"original/{label}", "sha256": sha256(orig / label),
                           "bytes": (orig / label).stat().st_size, "source_path": str(src)})
    with open(output / "original_manifest.json", "w", encoding="utf-8") as fh:
        json.dump({"files": loaded, "captured_utc": utcnow()}, fh, ensure_ascii=False, indent=2)
    result["sources"] = loaded
    with open(output / "result.json", "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    (output / "report.md").write_text(
        f"# 多步骤科研数据分析报告\n\n- case_id：`{case_id}`\n- 状态：**failed**\n- 原因：{reason}\n\n"
        "本报告不包含推断统计结果；失败原因与输入快照已保留，供复核与重跑。\n", encoding="utf-8")
    return result


def main():
    ap = argparse.ArgumentParser(description="Run auto planning, checkpointed analysis, contract binding and verification.")
    ap.add_argument("--input", dest="input_dir", default="/input")
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--plan", default=None, help="use an explicit/edited plan instead of auto planning")
    ap.add_argument("--values", default=None, help="result_values.json override path (default: <work>/result_values.json if present)")
    ap.add_argument("--no-archive", action="store_true")
    ap.add_argument("--keep-stages", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    input_dir = Path(args.input_dir).resolve()
    case_path = Path(args.case).resolve() if args.case else (input_dir / "case.json")
    task_path = Path(args.task).resolve() if args.task else (input_dir / "task.md")
    work = Path(args.work).resolve()
    output = Path(args.output).resolve()
    work.mkdir(parents=True, exist_ok=True)
    case = load_json(case_path) if case_path.is_file() else {}
    case_id = find_case_id(case) if case else None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stage = work / f".stage_{safe_id(case_id or 'case')}_{stamp}_{os.getpid()}"
    plan_dir = stage / "plan"
    run_work = stage / "work"
    run_out = stage / "out"
    stage_logs = stage / "logs"
    for d in (plan_dir, stage_logs):
        d.mkdir(parents=True, exist_ok=True)
    main_log = work / "auto_pipeline.log"

    def log(msg):
        with open(main_log, "a", encoding="utf-8") as fh:
            fh.write(f"[{utcnow()}] {msg}\n")
        if not args.quiet:
            print(msg)

    log(f"auto_pipeline start case={case_id} input={input_dir} stage={stage}")
    if not case_path.is_file():
        reason = f"case.json not found at {case_path}"
        log(reason)
        if not args.no_archive:
            archive_existing(output, work, case_id or "unknown")
        write_minimal_failure(output, case_path, task_path, reason)
        return 2

    # 1. Plan.
    plan_path = None
    if args.plan:
        plan_path = Path(args.plan).resolve()
        if not plan_path.is_file():
            reason = f"explicit plan not found: {plan_path}"
            log(reason)
            if not args.no_archive:
                archive_existing(output, work, case_id or "unknown")
            write_minimal_failure(output, case_path, task_path, reason)
            return 2
        log(f"using explicit plan {plan_path}")
    else:
        auto_plan_path = plan_dir / "pipeline_plan.auto.json"
        context_path = plan_dir / "pipeline_plan.auto.context.json"
        cmd = [sys.executable, str(SCRIPTS / "auto_plan.py"), "--case", str(case_path),
               "--task", str(task_path), "--input", str(input_dir), "--out", str(auto_plan_path),
               "--context", str(context_path), "--work", str(work)]
        code, stdout, stderr = run_cmd("auto_plan", cmd, input_dir, stage_logs / "auto_plan.log")
        log(f"auto_plan exit={code} stdout={stdout.strip()[:1000]}")
        if not auto_plan_path.is_file():
            reason = f"auto planning failed (exit {code}): {stderr.strip()[-800:] or stdout.strip()[-800:]}"
            log(reason)
            if not args.no_archive:
                archive_existing(output, work, case_id or "unknown")
            write_minimal_failure(output, case_path, task_path, reason)
            return 2
        plan_path = auto_plan_path
        if context_path.is_file():
            # Keep context with the plan so run_pipeline publishes it into the output.
            shutil.copy2(context_path, plan_dir / "pipeline_plan.context.json")

    if not plan_path.is_file():
        reason = "plan file missing after planning"
        log(reason)
        if not args.no_archive:
            archive_existing(output, work, case_id or "unknown")
        write_minimal_failure(output, case_path, task_path, reason)
        return 2

    # 2. Checkpointed pipeline.
    cmd = [sys.executable, str(SCRIPTS / "run_pipeline.py"), "--plan", str(plan_path),
           "--work", str(run_work), "--output", str(run_out)]
    code, stdout, stderr = run_cmd("run_pipeline", cmd, plan_path.parent, stage_logs / "run_pipeline.log", timeout=850)
    log(f"run_pipeline exit={code} stdout={stdout.strip()[:1000]}")
    if code not in (0, 3) or not (run_out / "analysis" / "analysis_results.json").is_file():
        log(f"WARNING: pipeline exit {code}; result will be built from available artifacts only")

    # Publish plan context as evidence, and a run_info describing this run.
    if run_out.is_dir():
        ctx = plan_dir / "pipeline_plan.context.json"
        if ctx.is_file():
            shutil.copy2(ctx, run_out / "pipeline_plan.context.json")
        run_info = {
            "case_id": case_id, "case_path": str(case_path), "task_path": str(task_path),
            "input_dir": str(input_dir), "work": str(work), "output": str(output),
            "stage": str(stage), "plan_path": str(plan_path), "plan_sha256": sha256(plan_path),
            "pipeline_exit_code": code, "pipeline_stdout": stdout[-2000:], "pipeline_stderr": stderr[-2000:],
            "started_utc": utcnow(),
            "note": "status/contract fields are in result.json; this file records the run inputs and exit code.",
        }
        with open(run_out / "run_info.json", "w", encoding="utf-8") as fh:
            json.dump(run_info, fh, ensure_ascii=False, indent=2)
        # Also copy stage logs into published logs for traceability.
        if (run_out / "logs").is_dir():
            for lf in stage_logs.glob("*.log"):
                shutil.copy2(lf, run_out / "logs" / ("auto_" + lf.name))
        else:
            (run_out / "logs").mkdir(parents=True, exist_ok=True)
            for lf in stage_logs.glob("*.log"):
                shutil.copy2(lf, run_out / "logs" / ("auto_" + lf.name))

    # 3. Contract binding + verification.
    values_path = Path(args.values).resolve() if args.values else (work / "result_values.json")
    if not values_path.is_file():
        values_path = None
    result = None
    if run_out.is_dir():
        cmd = [sys.executable, str(SCRIPTS / "auto_result.py"), "--case", str(case_path),
               "--task", str(task_path), "--output", str(run_out)]
        if values_path:
            cmd += ["--values", str(values_path)]
        rcode, rstdout, rstderr = run_cmd("auto_result", cmd, plan_path.parent, stage_logs / "auto_result.log")
        log(f"auto_result exit={rcode} stdout={rstdout.strip()[:1000]}")
        if (run_out / "result.json").is_file():
            try:
                result = load_json(run_out / "result.json")
            except Exception:
                result = None

    # 4. Publish or fail honestly.
    usable = result is not None and result.get("status") in {
        "success", "partial", "failed", "complete", "completed", "answered", "ok", "passed"}
    if not usable:
        reason = f"result.json unavailable after pipeline exit {code}: {stderr.strip()[-500:]}"
        log(reason)
        if not args.no_archive:
            archive_existing(output, work, case_id or "unknown")
        write_minimal_failure(output, case_path, task_path, reason)
        return 2

    archived = None
    if not args.no_archive:
        archived = archive_existing(output, work, case_id or "unknown")
        if archived:
            log(f"archived previous output to {archived}")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        # Only reached when --no-archive and output remained nonempty.
        shutil.rmtree(output)
    shutil.copytree(run_out, output)
    log(f"published {output} status={result.get('status')} contract={result.get('contract', {}).get('filled')}/{result.get('contract', {}).get('total')} verification={(result.get('verification') or {}).get('status')}")
    if not args.quiet:
        print(json.dumps({
            "status": result.get("status"),
            "case_id": result.get("case_id"),
            "output": str(output),
            "contract_filled": result.get("contract", {}).get("filled"),
            "contract_total": result.get("contract", {}).get("total"),
            "unresolved": result.get("contract", {}).get("unresolved", []),
            "verification": (result.get("verification") or {}).get("status"),
            "verification_summary": (result.get("verification") or {}).get("summary"),
            "pipeline_exit_code": code,
            "archived_previous": str(archived) if archived else None,
            "stage": str(stage),
        }, ensure_ascii=False, indent=2))
    # A structurally valid failed result is published for honesty, but still exit 2.
    return 2 if result.get("status") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
