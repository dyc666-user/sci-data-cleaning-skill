#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Checkpointed multi-step scientific analysis: inspect -> statistics -> figures -> report.

Uses the bundled deterministic CLIs, preserves real logs, supports safe resume only
when plan and source hashes are unchanged, and audits cross-stage provenance.
Exit 0 success; 1 preflight/usage error; 2 failed; 3 partial with explicit limits.
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def resolve_path(value, base):
    p = Path(value)
    return p if p.is_absolute() else (base / p).resolve()


def execute_step(name, command, cwd, logs, state):
    step = state["steps"].setdefault(name, {"attempts": 0})
    step["attempts"] = int(step.get("attempts", 0)) + 1
    step["status"] = "running"
    step["started_utc"] = utcnow()
    started = utcnow()
    try:
        proc = subprocess.run(command, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600, check=False)
        code = proc.returncode
        stdout, stderr = proc.stdout, proc.stderr
    except Exception as exc:
        code, stdout, stderr = 1, "", f"{type(exc).__name__}: {exc}"
    log = logs / f"{name}.log"
    log.write_text(f"command={json.dumps(command, ensure_ascii=False)}\nstarted={started}\nexit={code}\n"
                   f"--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}", encoding="utf-8")
    step.update({"status": "success" if code == 0 else ("partial" if code == 3 else "failed"),
                 "exit_code": code, "completed_utc": utcnow(), "log": str(log),
                 "command": command, "error": None if code in {0, 3} else stderr[-4000:]})
    return step["status"]


def can_resume(state, name, required):
    step = state.get("steps", {}).get(name, {})
    return (step.get("status") in {"success", "partial"} and
            all(Path(p).is_file() for p in required))


def portable_analysis_report(work):
    path = work / "analysis" / "report.md"
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8")
    results_path = work / "analysis" / "analysis_results.json"
    if results_path.is_file():
        for result in read_json(results_path).get("analyses", []):
            figure = result.get("figure")
            if figure:
                text = text.replace(str(figure), f"analysis/{Path(figure).name}")
    return text


def compose_report(work, state, source_hash):
    lines = ["# 多步骤科研数据分析报告", "",
             "本报告由同一计划的统计与可视化产物自动汇总；数值不在此手工转录。", "",
             f"- case_id：`{state.get('case_id')}`",
             f"- 输入 SHA256：`{source_hash}`",
             f"- 计划 SHA256：`{state.get('plan_sha256')}`",
             f"- 流水线状态：**{state.get('status', 'running')}**", "",
             "## 执行检查点", "", "|步骤|状态|退出码|日志|", "|---|---|---:|---|"]
    for name in ("inspect", "analyze", "analyze_check", "figures", "figure_audit"):
        step = state["steps"].get(name, {})
        lines.append(f"|{name}|{step.get('status', 'not_run')}|{step.get('exit_code', '')}|logs/{name}.log|")
    lines += ["", "## 图件与图注", ""]
    figure_manifest = work / "figures" / "figure_manifest.json"
    if figure_manifest.is_file():
        manifest = read_json(figure_manifest)
        for figure in manifest.get("figures", []):
            if figure.get("status") == "success":
                lines += [f"### {figure['id']}", "", f"![{figure.get('alt_text', figure['id'])}](figures/{figure['id']}.png)", "",
                          figure.get("caption", ""), ""]
        captions = work / "figures" / "captions.md"
        if captions.is_file():
            lines += ["### 逐面板口径与替代文本", "", captions.read_text(encoding="utf-8"), ""]
    analysis_text = portable_analysis_report(work)
    if analysis_text:
        lines += ["## 统计结果（由 analysis_results.json 生成）", "", analysis_text]
    lines += ["## 限制与失败", ""]
    limits = [f"{name}: {step.get('error')}" for name, step in state["steps"].items() if step.get("status") == "failed"]
    lines += [f"- {x}" for x in limits] if limits else ["- 当前检查点无失败；各分析自身限制见上方统计报告与图件 manifest。"]
    path = work / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def cross_audit(work, state):
    failures, warnings, checks = [], [], []
    analysis_path = work / "analysis" / "analysis_results.json"
    figure_path = work / "figures" / "figure_manifest.json"
    analysis = read_json(analysis_path) if analysis_path.is_file() else None
    figures = read_json(figure_path) if figure_path.is_file() else None
    for label, doc in (("analysis", analysis), ("figures", figures)):
        if doc is not None:
            if doc.get("source", {}).get("sha256") != state.get("source_sha256"):
                failures.append(f"{label} source SHA256 differs from current input")
            if doc.get("case_id") != state.get("case_id"):
                failures.append(f"{label} case_id differs from plan")
    if analysis and figures:
        if analysis["source"]["sha256"] != figures["source"]["sha256"]:
            failures.append("analysis and figures used different sources")
        arows = analysis.get("cleaning", {}).get("row_count_analyzable")
        frows = figures.get("cleaning", {}).get("row_count_analyzable")
        if arows != frows:
            failures.append(f"analysis rows {arows} != figure rows {frows}")
        else:
            checks.append(f"same cleaned row count: {arows}")
        if analysis.get("cleaning", {}).get("duplicates") != figures.get("cleaning", {}).get("duplicates"):
            failures.append("analysis and figure duplicate policies differ")
        for scope in state.get("analysis_scope", []):
            for figure in figures.get("figures", []):
                mapping_path = work / "figures" / figure.get("mapping", "")
                if not mapping_path.is_file():
                    continue
                mapping = read_json(mapping_path)
                for panel in mapping.get("panels", []):
                    if (panel.get("type") in {"box", "bar"} and
                        panel.get("source_columns") == [scope.get("group"), scope.get("outcome")]):
                        actual = panel.get("filter", {}).get(scope["group"])
                        if actual is None or set(map(str, actual)) != set(map(str, scope["groups"])):
                            failures.append(f"{scope.get('id')} and {figure.get('id')}/{panel.get('id')} use different group scopes")
    report = work / "report.md"
    if not report.is_file():
        failures.append("composed report missing")
    else:
        text = report.read_text(encoding="utf-8")
        if (state.get("source_sha256") or "SOURCE_MISSING") not in text:
            failures.append("report lacks current source SHA256")
        generated_analysis = portable_analysis_report(work)
        if generated_analysis and generated_analysis not in text:
            failures.append("report does not embed the complete generated statistical report")
    if analysis and analysis.get("status") == "partial" and not analysis.get("limitations"):
        failures.append("partial analysis lacks limitations")
    if figures and figures.get("status") == "partial" and not figures.get("limitations"):
        failures.append("partial figures lack limitations")
    inventory = work / "input_inventory.json"
    if inventory.is_file():
        inv = read_json(inventory)
        if inv.get("errors"):
            warnings.append(f"input inventory has {len(inv['errors'])} file-level error(s); inspect source relevance")
    else:
        failures.append("input inventory missing")
    audit = {"status": "pass" if not failures else "fail", "failures": failures, "warnings": warnings,
             "checks": checks, "source_sha256": state.get("source_sha256"), "plan_sha256": state.get("plan_sha256"),
             "numeric_backfill": "statistics report and captions are copied programmatically from their JSON-linked generators; no manual number transcription",
             "visual_review": "actual PNG review remains required; see figures/visual_audit.json"}
    atomic_json(work / "pipeline_audit.json", audit)
    return audit


def publish(work, output, plan_path, state):
    output.mkdir(parents=True, exist_ok=True)
    for name in ("input_inventory.json", "report.md", "pipeline_audit.json", "pipeline_state.json"):
        src = work / name
        if src.is_file():
            shutil.copy2(src, output / name)
    for name in ("analysis", "figures", "logs"):
        src = work / name
        if src.is_dir():
            shutil.copytree(src, output / name, dirs_exist_ok=True)
    # Publish output-relative figure paths inside the copied analysis results/report.
    published_results = output / "analysis" / "analysis_results.json"
    if published_results.is_file():
        try:
            doc = read_json(published_results)
            for a in doc.get("analyses", []):
                fig = a.get("figure")
                if isinstance(fig, str) and fig:
                    a["figure"] = "analysis/" + Path(fig).name
            atomic_json(published_results, doc)
        except Exception:
            pass
    published_report = output / "analysis" / "report.md"
    if published_report.is_file():
        try:
            text = published_report.read_text(encoding="utf-8")
            work_results = work / "analysis" / "analysis_results.json"
            if work_results.is_file():
                for a in read_json(work_results).get("analyses", []):
                    fig = a.get("figure")
                    if isinstance(fig, str) and fig:
                        text = text.replace(str(fig), "analysis/" + Path(fig).name)
            published_report.write_text(text, encoding="utf-8")
        except Exception:
            pass
    shutil.copy2(plan_path, output / "pipeline_plan.original.json")
    resolved_plan = read_json(plan_path)
    resolved_plan["source"]["path"] = str(resolve_path(resolved_plan["source"]["path"], plan_path.parent))
    resolved_plan["input_dir"] = str(resolve_path(resolved_plan.get("input_dir", "/input"), plan_path.parent))
    atomic_json(output / "pipeline_plan.json", resolved_plan)
    code_dir = output / "code"
    code_dir.mkdir(exist_ok=True)
    for name in ("run_pipeline.py", "inspect_inputs.py", "analyze.py", "check_analysis.py",
                 "visualize.py", "audit_figure.py", "common.py", "table_io.py",
                 "auto_plan.py", "auto_result.py", "verify_outputs.py", "auto_pipeline.py"):
        src = SCRIPTS / name
        if src.is_file():
            shutil.copy2(src, code_dir / name)
    files = []
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.name != "pipeline_manifest.json":
            files.append({"path": path.relative_to(output).as_posix(), "bytes": path.stat().st_size, "sha256": sha256(path)})
    atomic_json(output / "pipeline_manifest.json",
                {"case_id": state.get("case_id"), "status": state.get("status"), "files": files,
                 "note": "Pipeline artifacts only; result.json is assembled separately against the case output_contract."})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    plan_path = Path(args.plan).resolve()
    work, output = Path(args.work).resolve(), Path(args.output).resolve()
    try:
        plan = read_json(plan_path)
        if not plan.get("case_id") or not plan.get("source", {}).get("path"):
            raise ValueError("plan requires case_id and source.path")
        if not plan.get("analyses") and not plan.get("figures"):
            raise ValueError("plan must request at least one analysis or figure")
        if work == output or work in output.parents or output in work.parents:
            raise ValueError("work and output must be separate, non-nested directories")
        had_work_content = work.exists() and any(work.iterdir())
        had_output_content = output.exists() and any(output.iterdir())
        if not args.resume and (had_work_content or had_output_content):
            raise ValueError("nonempty work/output requires --resume or new case-specific directories")
        work.mkdir(parents=True, exist_ok=True); output.mkdir(parents=True, exist_ok=True)
        logs = work / "logs"; logs.mkdir(exist_ok=True)
        source_path = resolve_path(plan["source"]["path"], plan_path.parent)
        plan_hash = sha256(plan_path)
        state_path = work / "pipeline_state.json"
        previous = read_json(state_path) if args.resume and state_path.is_file() else None
        if args.resume and previous is None and (had_work_content or had_output_content):
            raise ValueError("resume requires an existing pipeline_state.json; use new empty directories")
        state = {"schema_version": "multistep-pipeline/v1", "case_id": plan["case_id"],
                 "plan_sha256": plan_hash, "source_path": str(source_path),
                 "source_sha256": sha256(source_path) if source_path.is_file() else None,
                 "analysis_scope": [{"id": a.get("id"), "type": a.get("type"), "group": a.get("group"),
                                     "outcome": a.get("outcome"), "groups": a.get("groups", [])}
                                    for a in plan.get("analyses", []) if a.get("type") == "group_compare" and a.get("groups")],
                 "status": "running", "steps": {}, "invalidation": None,
                 "last_run": {"started_utc": utcnow(), "skipped": []}}
        if previous:
            if previous.get("plan_sha256") == plan_hash and previous.get("source_sha256") == state["source_sha256"]:
                state["steps"] = previous.get("steps", {})
            else:
                raise ValueError("plan/source hash changed; use new empty work/output directories to prevent stale artifacts")
        atomic_json(state_path, state)
        if not source_path.is_file():
            state["steps"]["inspect"] = {"status": "failed", "exit_code": 1,
                                         "error": f"source file not found: {source_path}"}
            state["status"] = "failed"
            report = compose_report(work, state, "SOURCE_MISSING")
            audit = cross_audit(work, state)
            state["status"] = "failed"; state["last_run"]["completed_utc"] = utcnow()
            atomic_json(state_path, state); publish(work, output, plan_path, state)
            print(f"ERROR: source file not found: {source_path}", file=sys.stderr)
            return 2
        input_dir = resolve_path(plan.get("input_dir", "/input"), plan_path.parent)
        inventory = work / "input_inventory.json"
        if can_resume(state, "inspect", [inventory]):
            state["last_run"]["skipped"].append("inspect")
        else:
            execute_step("inspect", [sys.executable, str(SCRIPTS / "inspect_inputs.py"), "--input-dir", str(input_dir),
                                     "--out", str(inventory)], plan_path.parent, logs, state)
        atomic_json(state_path, state)
        analyses = plan.get("analyses", [])
        analysis_required = [work / "analysis" / n for n in ("analysis_results.json", "cleaned.csv", "report.md")]
        if not analyses:
            state["steps"]["analyze"] = {"status": "skipped", "reason": "no analyses requested"}
            state["steps"]["analyze_check"] = {"status": "skipped", "reason": "no analyses requested"}
        elif state["steps"].get("inspect", {}).get("status") == "failed":
            state["steps"]["analyze"] = {"status": "skipped", "reason": "upstream inspect failed"}
        elif (can_resume(state, "analyze", analysis_required) and
              state["steps"].get("analyze_check", {}).get("status") in {"success", "partial"}):
            state["last_run"]["skipped"].extend(["analyze", "analyze_check"])
        else:
            execute_step("analyze", [sys.executable, str(SCRIPTS / "analyze.py"), "--plan", str(plan_path),
                                     "--outdir", str(work / "analysis")], plan_path.parent, logs, state)
            if analysis_required[0].is_file():
                cmd = [sys.executable, str(SCRIPTS / "check_analysis.py"), "--results", str(analysis_required[0]),
                       "--cleaned", str(analysis_required[1]), "--report", str(analysis_required[2])]
                if read_json(analysis_required[0]).get("status") == "partial":
                    cmd.append("--allow-partial")
                execute_step("analyze_check", cmd, plan_path.parent, logs, state)
            else:
                state["steps"]["analyze_check"] = {"status": "failed", "error": "analysis_results.json missing"}
        figures = plan.get("figures", [])
        figure_required = [work / "figures" / n for n in ("figure_manifest.json", "captions.md", "visual_audit.json")]
        if not figures:
            state["steps"]["figures"] = {"status": "skipped", "reason": "no figures requested"}
            state["steps"]["figure_audit"] = {"status": "skipped", "reason": "no figures requested"}
        elif state["steps"].get("inspect", {}).get("status") == "failed":
            state["steps"]["figures"] = {"status": "skipped", "reason": "upstream inspect failed"}
        elif (can_resume(state, "figures", figure_required) and
              state["steps"].get("figure_audit", {}).get("status") in {"success", "partial"}):
            state["last_run"]["skipped"].extend(["figures", "figure_audit"])
        else:
            execute_step("figures", [sys.executable, str(SCRIPTS / "visualize.py"), "--plan", str(plan_path),
                                     "--outdir", str(work / "figures")], plan_path.parent, logs, state)
            if figure_required[0].is_file():
                cmd = [sys.executable, str(SCRIPTS / "audit_figure.py"), "--outdir", str(work / "figures")]
                if read_json(figure_required[0]).get("status") == "partial":
                    cmd.append("--allow-partial")
                execute_step("figure_audit", cmd, plan_path.parent, logs, state)
            else:
                state["steps"]["figure_audit"] = {"status": "failed", "error": "figure_manifest.json missing"}
        productive = [state["steps"].get(n, {}).get("status") for n in ("analyze", "figures")]
        failed = [n for n, s in state["steps"].items() if s.get("status") == "failed"]
        partial = any(s == "partial" for s in productive)
        has_product = any(s in {"success", "partial"} for s in productive)
        state["status"] = "failed" if not has_product else ("partial" if failed or partial else "success")
        compose_report(work, state, state["source_sha256"])
        audit = cross_audit(work, state)
        if audit["status"] == "fail":
            state["status"] = "partial" if any(s in {"success", "partial"} for s in productive) else "failed"
            state["steps"]["pipeline_audit"] = {"status": "failed", "error": audit["failures"]}
        else:
            state["steps"]["pipeline_audit"] = {"status": "success", "exit_code": 0}
        if state["status"] == "partial" and failed:
            state["status"] = "partial"
        state["last_run"]["completed_utc"] = utcnow()
        state["environment"] = {"python": platform.python_version(), "platform": platform.platform()}
        compose_report(work, state, state["source_sha256"])
        atomic_json(state_path, state)
        publish(work, output, plan_path, state)
        print(f"OK status={state['status']} skipped={state['last_run']['skipped']} output={output}")
        return 0 if state["status"] == "success" else (3 if state["status"] == "partial" else 2)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
