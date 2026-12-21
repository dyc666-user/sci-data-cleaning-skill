#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run.py — one-command orchestrator for the whole paper → template-fitted deck flow.

  python $SKILL/scripts/run.py --input /input --work /app/work --output /app/output --stage prepare
  # (agent writes /app/work/deck_plan.json from the scaffold)
  python $SKILL/scripts/run.py --input /input --work /app/work --output /app/output --stage finish

prepare  = inspect (template/layouts/fonts) + extract (paper text, figures) + scaffold (deck_plan_draft.json)
finish   = build (editable PPTX on the real template) + render (PDF/PNG) + verify (evidence, template,
           consistency, page deviations) + result (result.json per output_contract)
all      = prepare + finish (deck_plan.json must already exist)
Single stages are also accepted: inspect|extract|scaffold|build|render|verify|result.
Every stage is logged with its duration in <work>/run_timing.json. Pure standard library.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for stream in (sys.stdout, sys.stderr):  # keep console output safe on GBK/cp1252 terminals
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def sh(cmd, timeout=600):
    t0 = time.time()
    proc = subprocess.run([sys.executable, *cmd], capture_output=True, timeout=timeout)
    return {"cmd": " ".join(cmd), "code": proc.returncode, "seconds": round(time.time() - t0, 2),
            "stdout": proc.stdout.decode("utf-8", "replace")[-2000:], "stderr": proc.stderr.decode("utf-8", "replace")[-2000:]}


def find_case(input_dir: Path):
    for cand in sorted(input_dir.rglob("case.json")):
        return cand
    for cand in sorted(input_dir.rglob("*.json")):
        return cand
    return None


def pick_paper(inventory: dict):
    pdfs = {rel: meta for rel, meta in inventory.get("files", {}).items() if meta.get("kind") == "pdf"}
    if not pdfs:
        return None
    for rel in pdfs:
        if re.search(r"paper|manuscript|article|main|论文", rel, re.I):
            return rel
    return max(pdfs, key=lambda r: pdfs[r].get("bytes", 0))


def stage_inspect(args, log):
    out = args.work / "input_inventory.json"
    res = sh([str(HERE / "inspect_inputs.py"), "--input-dir", str(args.input), "--out", str(out),
              "--profile-out", str(args.work / "template_profile.json")])
    log["inspect"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    return res["code"]


def stage_extract(args, log):
    inventory = json.loads((args.work / "input_inventory.json").read_text(encoding="utf-8"))
    paper = pick_paper(inventory)
    summary = {"paper": paper, "figures_json": None, "paper_text": None, "status": "skipped", "notes": []}
    if not paper:
        summary["notes"].append("No PDF in the inputs; figure extraction skipped (material may be text or an existing deck).")
    elif not (shutil.which("pdftotext") and shutil.which("pdftoppm")):
        try:
            import fitz  # noqa: F401
        except Exception:
            summary.update(status="unavailable", notes=["pdftotext/pdftoppm and PyMuPDF are both missing; cannot extract figures or text here."])
    if paper and summary["status"] == "skipped":
        out_dir = args.work / "figures" / Path(paper).stem
        res = sh([str(HERE / "extract_figures.py"), "--pdf", inventory["files"][paper]["path"], "--out-dir", str(out_dir), "--dpi", str(args.dpi)], timeout=300)
        log["extract"] = res
        print(res["stdout"].strip() or res["stderr"].strip())
        if res["code"] == 0 and (out_dir / "figures.json").is_file():
            figs = json.loads((out_dir / "figures.json").read_text(encoding="utf-8"))
            summary.update(status="ok", figures_json=str(out_dir / "figures.json"), paper_text=str(out_dir / "paper_text.json"),
                           figures=len(figs.get("figures", [])), low_confidence=sum(1 for f in figs.get("figures", []) if f.get("confidence") == "low"),
                           backend=figs.get("backend"), warnings=figs.get("warnings", []))
        else:
            summary.update(status="failed", notes=[f"extract_figures exit {res['code']}: {res['stderr'][-300:]}"])
        if summary.get("paper_text") and Path(summary["paper_text"]).is_file():
            write_plain_paper(Path(summary["paper_text"]), Path(summary["figures_json"]), args.work)
    (args.work / "extraction.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def write_plain_paper(paper_text_path: Path, figures_path: Path, work: Path):
    """Line-based, page-delimited text (easy to read in chunks) + a figure index with PNG paths."""
    data = load(paper_text_path, {}) or {}
    lines = ["# Paper text by page (verbatim from pdftotext -layout; quotes for evidence must be copied from here)", ""]
    for page in data.get("pages", []):
        lines += [f"## Page {page['page']}", "", page.get("text", "").strip(), ""]
    (work / "paper_plain.md").write_text("\n".join(lines), encoding="utf-8")
    figs = load(figures_path, {}) or {}
    if figs:
        out = ["# Extracted figures (use `png` path in the plan's image element; `label` must match evidence.ref)", "",
               "| label | page | confidence | png | caption |", "|---|---|---|---|---|"]
        for f in figs.get("figures", []):
            out.append(f"| {f.get('label')} | {f.get('page')} | {f.get('confidence')} | {figures_path.parent / f.get('png', '')} | {(f.get('caption') or '')[:160]} |")
        (work / "figures.md").write_text("\n".join(out) + "\n", encoding="utf-8")


def stage_scaffold(args, log):
    case = find_case(args.input)
    inventory = args.work / "input_inventory.json"
    if not case or not inventory.is_file():
        print("ERROR: case.json or input_inventory.json missing; run --stage inspect first", file=sys.stderr)
        return 1
    extraction = args.work / "extraction.json"
    figs = None
    if extraction.is_file():
        figs = json.loads(extraction.read_text(encoding="utf-8")).get("figures_json")
    cmd = [str(HERE / "make_deck_plan.py"), "--case", str(case), "--inventory", str(inventory), "--out", str(args.work / "deck_plan_draft.json")]
    if figs and Path(figs).is_file():
        cmd += ["--figures", figs]
    if args.mode != "auto":
        cmd += ["--mode", args.mode]
    if args.slides:
        cmd += ["--slides", str(args.slides)]
    res = sh(cmd)
    log["scaffold"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    return res["code"]


def stage_build(args, log):
    plan = Path(args.plan) if args.plan else args.work / "deck_plan.json"
    if not plan.is_file():
        print(f"ERROR: plan not found: {plan} (fill deck_plan_draft.json and save it as deck_plan.json)", file=sys.stderr)
        return 1
    res = sh([str(HERE / "create_deck.py"), "--plan", str(plan), "--outdir", str(args.output)])
    log["build"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    return res["code"]


def stage_render(args, log):
    cmd = [str(HERE / "render_deck.py"), "--outdir", str(args.output), "--dpi", str(args.preview_dpi)]
    if args.skip_render:
        cmd.append("--skip-render")
    res = sh(cmd, timeout=600)
    log["render"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    if not args.skip_render and res["code"] == 0:
        sheet = sh([str(HERE / "make_contact_sheet.py"), "--preview", str(args.output / "preview"), "--out", str(args.output / "preview" / "contact_sheet.png")], timeout=120)
        if sheet["code"] == 0:
            print(sheet["stdout"].strip())
    return res["code"]


def stage_verify(args, log):
    plan = args.output / "deck_plan.json"
    if not plan.is_file():
        print("ERROR: output/deck_plan.json missing; run --stage build first", file=sys.stderr)
        return 1
    cmd = [str(HERE / "verify_deck.py"), "--plan", str(plan), "--outdir", str(args.output)]
    if args.skip_render:
        cmd.append("--skip-render")
    res = sh(cmd, timeout=600)
    log["verify"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    return res["code"]


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


CONTRACT_KEYWORDS = [
    (("presentation", "pptx", "deck", "slide_file", "editable"), ("presentation", "pptx")),
    (("evidence", "mapping", "source_map", "citation", "traceab"), ("evidence_map",)),
    (("notes", "speaker", "script", "备注", "讲稿"), ("speaker_notes",)),
    (("render", "preview", "pdf", "png", "export", "导出", "渲染"), ("render",)),
    (("template", "layout", "master", "模板", "版式"), ("template_check", "consistency_report")),
    (("deviation", "diff", "bias", "偏差"), ("page_deviation", "change_log")),
    (("consisten", "batch"), ("consistency_report",)),
    (("verif", "check", "qa", "validation"), ("verification",)),
    (("change", "version", "history", "log", "record", "修改", "版本"), ("change_log", "run_log")),
    (("source", "input", "material", "来源", "材料"), ("sources",)),
    (("status", "state", "状态"), ("status",)),
    (("limitation", "missing", "限制", "缺失"), ("limitations",)),
    (("uncertain", "不确定"), ("uncertainty",)),
    (("figure", "image", "chart", "图"), ("figures",)),
]


def map_contract_fields(case_data, values, out):
    """Give every output_contract field a real value even when its name differs from ours."""
    sys.path.insert(0, str(HERE))
    import build_result
    contract = build_result.find_contract(case_data)
    fields = build_result.contract_fields(contract) if contract is not None else {}
    artifacts = {p.name: str(p) for p in sorted(out.iterdir()) if p.is_file()}
    artifacts["preview"] = str(out / "preview")
    for name in fields:
        if name in values and values[name] not in (None, "", [], {}):
            continue
        lowered = name.lower()
        matched = None
        for keys, targets in CONTRACT_KEYWORDS:
            if any(k in lowered for k in keys):
                matched = targets
                break
        if matched:
            values[name] = values[targets[0]] if len(targets) == 1 else {t: values[t] for t in targets}
        else:
            values[name] = {"artifacts": artifacts, "note": "contract field mapped to the full artifact list; see files in the output directory"}
    return values


def stage_result(args, log):
    case = find_case(args.input)
    if not case:
        print("ERROR: case.json not found", file=sys.stderr)
        return 1
    case_data = load(case, {})
    out = args.output
    verification = load(out / "verification.json", {})
    render = load(out / "render_log.json", {})
    visual = load(out / "visual_review.json")
    issues = load(out / "issues.json", {}).get("issues", [])
    extraction = load(args.work / "extraction.json", {})
    inventory = load(args.work / "input_inventory.json", {})
    failures = verification.get("failures", [])
    limitations = []
    if (out / "presentation.pptx").is_file() is False:
        limitations.append("No editable presentation.pptx was produced.")
    if render.get("preview_status") != "ok":
        limitations.append(f"Rendered preview unavailable: {render.get('preview_reason', 'no renderer')}")
    if not visual or visual.get("status") != "done":
        limitations.append("Per-page visual review not recorded (visual_review.json pending).")
    for code in sorted({f.get("code") for f in failures}):
        limitations.append(f"Verification failures of type {code}: {sum(1 for f in failures if f.get('code') == code)}")
    for item in issues:
        if item.get("severity", "limitation") == "limitation":
            limitations.append(f"{item.get('code')} on slide {item.get('slide')}: {item.get('disposition', item.get('detail'))}")
    for w in extraction.get("warnings", []):
        if re.search(r"no text layer|OCR|failed|encrypted", w, re.I):
            limitations.append(f"Figure extraction: {w}")
    if (load(out / "deck_manifest.json") or {}).get("notes_in_pptx") is False:
        limitations.append("Template has no notes master: speaker notes are delivered in speaker_notes.md, not inside the PPTX.")
    unc = {"low_confidence_figures": extraction.get("low_confidence", 0),
           "low_confidence_note": "figures with confidence=low were cropped from a whole page or a thin band; compare with the PDF page before presenting",
           "text_fit_is_estimate": "Text overflow is estimated with an empirical character-width model, not a layout engine; the rendered PNGs are the final check.",
           "font_substitutions": [n for n in (load(args.work / "deck_plan_draft.json", {}) or {}).get("notes", []) if "substituted" in n or "fallback" in n]}
    status = "success" if (not limitations and verification.get("status") == "pass") else ("partial" if (out / "presentation.pptx").is_file() else "failed")
    if status == "success" and not limitations:
        limitations = []
    values = {
        "status": status,
        "presentation": str(out / "presentation.pptx"),
        "pptx": str(out / "presentation.pptx"),
        "evidence_map": str(out / "evidence_map.json"),
        "speaker_notes": str(out / "speaker_notes.md"),
        "deck_plan": str(out / "deck_plan.json"),
        "render": {"pdf": str(out / "slides.pdf") if (out / "slides.pdf").is_file() else None,
                   "png": [p["path"] for p in render.get("png", [])], "renderer": render.get("renderer"), "status": render.get("preview_status")},
        "template_check": str(out / "template_check.json"),
        "consistency_report": str(out / "consistency_report.json"),
        "page_deviation": str(out / "page_deviation.json"),
        "verification": str(out / "verification.json"),
        "change_log": str(out / "change_log.json"),
        "sources": [{"path": m["path"], "sha256": m.get("sha256"), "role": ("paper" if m.get("kind") == "pdf" else "template_or_deck")} for m in inventory.get("files", {}).values()],
        "uncertainty": unc,
        "limitations": limitations,
        "issues": issues,
        "figures": {"count": extraction.get("figures", 0), "json": extraction.get("figures_json")},
        "run_log": str(out / "run_log.json"),
    }
    values_path = args.work / "result_values.json"
    values_path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
    values = map_contract_fields(case_data, values, out)
    values_path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
    res = sh([str(HERE / "build_result.py"), "--case", str(case), "--values", str(values_path), "--out", str(out / "result.json")])
    log["result"] = res
    print(res["stdout"].strip() or res["stderr"].strip())
    if res["code"] == 2:
        # contract field names differ from our keys: add every output file as a generic artifact map and retry
        contract = load(case, {})
        values["artifacts"] = {p.name: str(p) for p in sorted(out.iterdir()) if p.is_file()}
        values["outputs"] = values["artifacts"]
        values_path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        res = sh([str(HERE / "build_result.py"), "--case", str(case), "--values", str(values_path), "--out", str(out / "result.json")])
        print(res["stdout"].strip() or res["stderr"].strip())
    return res["code"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--stage", default="prepare",
                    choices=["prepare", "finish", "all", "inspect", "extract", "scaffold", "build", "render", "verify", "result"])
    ap.add_argument("--plan", help="plan file (default <work>/deck_plan.json)")
    ap.add_argument("--mode", default="auto", choices=["auto", "create", "adapt", "migrate"])
    ap.add_argument("--slides", type=int)
    ap.add_argument("--dpi", type=int, default=220, help="figure crop resolution")
    ap.add_argument("--preview-dpi", type=int, default=110, help="preview PNG resolution")
    ap.add_argument("--skip-render", action="store_true", help="development only: no PDF/PNG rendering")
    args = ap.parse_args()
    args.input, args.work, args.output = Path(args.input), Path(args.work), Path(args.output)
    for d in (args.work, args.output):
        d.mkdir(parents=True, exist_ok=True)
    timing_path = args.work / "run_timing.json"
    log = load(timing_path, {}) or {}
    stages = {"prepare": ["inspect", "extract", "scaffold"], "finish": ["build", "render", "verify", "result"],
              "all": ["inspect", "extract", "scaffold", "build", "render", "verify", "result"]}.get(args.stage, [args.stage])
    codes = {}
    for name in stages:
        t0 = time.time()
        code = {"inspect": stage_inspect, "extract": stage_extract, "scaffold": stage_scaffold, "build": stage_build,
                "render": stage_render, "verify": stage_verify, "result": stage_result}[name](args, log.setdefault("stages", {}))
        codes[name] = code
        log.setdefault("durations", {})[name] = round(time.time() - t0, 2)
        timing_path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
        if code not in (0, 2) and name in ("inspect", "build"):
            print(f"STOP: stage {name} failed with exit {code}", file=sys.stderr)
            return code
    if args.stage == "prepare":
        draft = args.work / "deck_plan_draft.json"
        print(f"NEXT: fill scientific content in {draft} (claims, titles, bodies, evidence quotes, notes), save as {args.work / 'deck_plan.json'}, "
              f"then run: python {Path(__file__).name} --input {args.input} --work {args.work} --output {args.output} --stage finish")
    return 0 if all(c in (0, 2) for c in codes.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
