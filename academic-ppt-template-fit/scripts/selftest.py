#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — regression suite for the academic-ppt-template-fit skill.

  python scripts/selftest.py [--skip-render] [--quick] [--report PATH] [--keep]

Runs from any cwd using only the skill folder + a temp dir. Synthetic assets come from
examples/make_example_assets.py; the branded templates / starting deck come from
../tests/make_test_template.py when that file exists (otherwise those cases are skipped).
python-pptx is optional: cases needing it are skipped when it is missing. Each case prints
PASS/FAIL/SKIP <name> and a one-line reason; the final line is
`OK selftest passed=N failed=M skipped=K` and the exit code is 0 only when failed == 0.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS, EXAMPLES = ROOT / "scripts", ROOT / "examples"
MAKE_TEST_TEMPLATE = ROOT.parent / "tests" / "make_test_template.py"
VISUAL_REVIEW = {"status": "done", "reviewed_pages": 6, "per_page": [{"slide": i, "ok": True, "notes": ""} for i in range(1, 7)], "unresolved": []}
CASES = [  # (name, method, requirements, runs in --quick)
    ("prepare_synthetic", "case_prepare", ("poppler",), True),
    ("finish_example_plan", "case_finish", ("render",), True),
    ("result_after_visual_review", "case_visual_review", ("render",), True),
    ("negative_quote_mismatch", "case_bad_quote", ("poppler",), False),
    ("negative_number_unsupported", "case_bad_number", ("poppler",), False),
    ("negative_figure_source_missing", "case_missing_figure", (), False),
    ("negative_layout_missing", "case_missing_layout", (), False),
    ("negative_long_body", "case_long_body", (), False),
    ("negative_exact_slide_count", "case_count_mismatch", (), False),
    ("adapt_titles_only", "case_adapt", ("templates",), False),
    ("finish_skip_render", "case_no_render", (), False),
    ("ooxml_fallback_builder", "case_ooxml_fallback", (), False),
]

try:
    import importlib.util
    HAS_PPTX = importlib.util.find_spec("pptx") is not None and importlib.util.find_spec("matplotlib") is not None
except Exception:
    HAS_PPTX = False
HAS_POPPLER = bool(shutil.which("pdftotext")) and bool(shutil.which("pdftoppm"))
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def run(script, *args, timeout=300):
    """Run a skill script with the current interpreter; returns CompletedProcess (utf-8)."""
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def dump(obj, path):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def tail(proc, n=220):
    return (proc.stderr.strip() or proc.stdout.strip()).replace("\n", " | ")[-n:]


def codes(outdir, filename):
    """Failure codes (verification.json) or issue codes (issues.json) of an output dir."""
    data = load(Path(outdir) / filename, {}) or {}
    return [item.get("code") for item in data.get("failures", data.get("issues", []))]


def make_tmpdir():
    """Temp workdir: $SELFTEST_TMP, then the system temp, then the cwd (sandboxes without %TEMP% access)."""
    for base in (os.environ.get("SELFTEST_TMP"), None, os.getcwd()):
        if base and not Path(base).is_dir():
            continue
        try:
            return Path(tempfile.mkdtemp(prefix="academic_ppt_selftest_", dir=base))
        except OSError:
            continue
    raise RuntimeError("no usable temporary directory (set SELFTEST_TMP)")


class Selftest:
    def __init__(self, args):
        self.args, self.results, self.fixtures, self.notes = args, [], {}, []
        self.tmp = make_tmpdir()

    # ---- infrastructure ------------------------------------------------------------------------
    def skip(self, name, reason):
        self.results.append({"name": name, "status": "SKIP", "reason": reason, "seconds": 0})
        print(f"SKIP {name}: {reason}")

    def case(self, name, fn, needs=(), quick=True):
        for need in needs:
            if need == "pptx" and not HAS_PPTX:
                return self.skip(name, "python-pptx/matplotlib not importable")
            if need == "poppler" and not HAS_POPPLER:
                return self.skip(name, "pdftotext/pdftoppm not on PATH")
            if need == "render" and self.args.skip_render:
                return self.skip(name, "--skip-render")
            if need == "templates" and not self.fixtures.get("templates"):
                return self.skip(name, self.fixtures.get("templates_reason", "test templates unavailable"))
        if self.args.quick and not quick:
            return self.skip(name, "--quick")
        t0 = time.time()
        try:
            reason = fn() or "ok"
            self.results.append({"name": name, "status": "PASS", "reason": reason, "seconds": round(time.time() - t0, 1)})
            print(f"PASS {name}: {reason}")
        except Exception as exc:  # AssertionError = expectation missed; anything else = crash
            reason = str(exc)[:220] if isinstance(exc, AssertionError) else f"{type(exc).__name__}: {str(exc).strip()[:160]}"
            self.results.append({"name": name, "status": "FAIL", "reason": reason, "seconds": round(time.time() - t0, 1)})
            print(f"FAIL {name}: {reason}")

    def run_flow(self, stage, work, output, plan=None, skip_render=False):
        cmd = ["run.py", "--input", self.fixtures["input"], "--work", work, "--output", output, "--stage", stage]
        return run(*cmd, *(["--plan", plan] if plan else []), *(["--skip-render"] if skip_render else []))

    def plan_variant(self, name, mutate):
        """Copy the example plan inside the plan home dir (relative asset paths keep resolving), mutate, save."""
        plan = load(self.fixtures["plan"])
        mutate(plan)
        path = Path(self.fixtures["plan"]).parent / name
        dump(plan, path)
        return path

    # ---- fixtures ------------------------------------------------------------------------------
    def setup(self):
        if not HAS_PPTX:
            raise AssertionError("python-pptx/matplotlib not importable")
        assets, inp, home = self.tmp / "assets", self.tmp / "input", self.tmp / "planhome"
        proc = subprocess.run([sys.executable, str(EXAMPLES / "make_example_assets.py"), "--outdir", str(assets)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        assert proc.returncode == 0, f"make_example_assets failed: {tail(proc)}"
        inp.mkdir()
        (home / "work").mkdir(parents=True)
        for name in ("case.json", "task.md"):
            shutil.copy2(EXAMPLES / "input" / name, inp / name)
        for name in ("synthetic_paper.pdf", "template.pptx", "figure1.png"):
            shutil.copy2(assets / name, inp / name)
            shutil.copy2(assets / name, home / "work" / name)
        shutil.copy2(EXAMPLES / "example_plan.json", home / "deck_plan.json")
        self.fixtures.update(input=inp, plan=home / "deck_plan.json", out=self.tmp / "out", templates=None)
        if MAKE_TEST_TEMPLATE.is_file():
            proc = subprocess.run([sys.executable, str(MAKE_TEST_TEMPLATE), "--outdir", str(self.tmp / "templates")],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            if proc.returncode == 0:
                self.fixtures["templates"] = self.tmp / "templates"
            else:
                self.fixtures["templates_reason"] = f"make_test_template.py failed: {tail(proc)}"
        else:
            self.fixtures["templates_reason"] = f"{MAKE_TEST_TEMPLATE} not found"

    # ---- cases ---------------------------------------------------------------------------------
    def case_prepare(self):
        work = self.tmp / "work"
        proc = self.run_flow("prepare", work, self.fixtures["out"])
        assert proc.returncode == 0, f"exit {proc.returncode}: {tail(proc)}"
        draft, extraction = load(work / "deck_plan_draft.json"), load(work / "extraction.json", {})
        assert draft and draft.get("mode") == "create", f"mode={draft and draft.get('mode')}"
        assert len(draft["slides"]) >= 4, f"only {len(draft['slides'])} scaffold slides"
        assert extraction.get("figures", 0) >= 1, f"figures found={extraction.get('figures')} ({extraction.get('notes')})"
        plain = work / "paper_plain.md"
        assert plain.is_file() and (work / "figures.md").is_file() and "## Page 2" in plain.read_text(encoding="utf-8"), "paper_plain.md / figures.md missing"
        return f"mode=create slides={len(draft['slides'])} figures={extraction['figures']}"

    def case_finish(self):
        out = self.fixtures["out"]
        proc = self.run_flow("finish", self.tmp / "work", out, plan=self.fixtures["plan"])
        assert proc.returncode == 0, f"exit {proc.returncode}: {tail(proc)}"
        ver, tc, cons, res = (load(out / n) for n in ("verification.json", "template_check.json", "consistency_report.json", "result.json"))
        assert ver["status"] == "pass", f"verification {ver['status']}: {ver['failures'][:2]}"
        assert tc["master_parts_unchanged"] and tc["layout_parts_unchanged"] and tc["theme_parts_unchanged"], f"template changed: {tc['changed_parts']}"
        assert cons["numbering"]["consistent"] and not cons["failures"], f"consistency: {cons['failures']} {cons['numbering']}"
        assert res["status"] == "partial" and any("visual review" in l for l in res["limitations"]), f"status={res['status']} limitations={res['limitations']}"
        pngs = len(list((out / "preview").glob("slide-*.png")))
        assert pngs == 6 and (out / "slides.pdf").is_file(), f"png={pngs} pdf={(out / 'slides.pdf').is_file()}"
        return f"verification=pass numbering={cons['numbering']['slides_with_number']}/5 png={pngs} result=partial"

    def case_visual_review(self):
        out = self.fixtures["out"]
        dump(VISUAL_REVIEW, out / "visual_review.json")
        proc = self.run_flow("result", self.tmp / "work", out)
        assert proc.returncode == 0, f"exit {proc.returncode}: {tail(proc)}"
        res = load(out / "result.json")
        assert res["status"] == "success", f"status={res['status']} limitations={res['limitations']}"
        return "result=success after visual_review.json status=done"

    def case_bad_quote(self):
        plan = self.plan_variant("bad_quote.json", lambda p: p["slides"][1]["evidence"][0].__setitem__("quote", "This sentence does not appear anywhere in the paper."))
        out = self.tmp / "neg_quote"
        proc = self.rebuild_and_verify(plan, out)
        found = codes(out, "verification.json")
        assert proc.returncode != 0 and "QUOTE_MISMATCH" in found, f"exit={proc.returncode} codes={found[:4]}"
        assert load(out / "verification.json")["checks"]["all_quotes_verified"] is False, "all_quotes_verified should be false"
        return f"exit={proc.returncode} QUOTE_MISMATCH x{found.count('QUOTE_MISMATCH')}"

    def rebuild_and_verify(self, plan, outdir):
        proc = run("create_deck.py", "--plan", plan, "--outdir", outdir)
        assert proc.returncode == 0, f"create_deck exit {proc.returncode}: {tail(proc)}"
        return run("verify_deck.py", "--plan", Path(outdir) / "deck_plan.json", "--outdir", outdir, "--skip-render")

    def case_bad_number(self):
        plan = self.plan_variant("bad_number.json", lambda p: p["slides"][1]["body"].__setitem__(0, {"text": "Coverage improved by 37 percentage points over the baseline."}))
        proc = self.rebuild_and_verify(plan, self.tmp / "neg_number")
        found = codes(self.tmp / "neg_number", "verification.json")
        assert proc.returncode != 0 and "NUMBER_UNSUPPORTED" in found, f"exit={proc.returncode} codes={sorted(set(found))}"
        return f"exit={proc.returncode} NUMBER_UNSUPPORTED x{found.count('NUMBER_UNSUPPORTED')}"

    def case_missing_figure(self):
        plan = self.plan_variant("missing_figure.json", lambda p: p["slides"][3]["elements"][1].__setitem__("path", "work/missing_figure.png"))
        out = self.tmp / "neg_figure"
        proc = run("create_deck.py", "--plan", plan, "--outdir", out)
        found = codes(out, "issues.json")
        assert proc.returncode == 0 and "FIGURE_SOURCE_MISSING" in found, f"exit={proc.returncode} issues={found}"
        from pptx import Presentation
        prs = Presentation(str(out / "presentation.pptx"))
        assert len(prs.slides) == 6 and any(s.name == "FigureMissing" for s in prs.slides[3].shapes), "expected 6 slides + FigureMissing textbox on slide 4"
        return f"deck built with 6 slides + FigureMissing textbox; issues={found}"

    def case_missing_layout(self):
        plan = self.plan_variant("missing_layout.json", lambda p: p["slides"][1].__setitem__("layout", "No Such Layout"))
        proc = self.rebuild_and_verify(plan, self.tmp / "neg_layout")
        found = codes(self.tmp / "neg_layout", "issues.json")
        assert proc.returncode == 0 and "LAYOUT_MISSING" in found, f"verify exit={proc.returncode} issues={found} failures={codes(self.tmp / 'neg_layout', 'verification.json')[:3]}"
        return f"deck built (verify pass); issues={found}"

    def case_long_body(self):
        def mutate(p):
            p["slides"][1]["body"] = [{"text": "Structured retrieval targets evidence coverage in synthetic benchmarks using explicit links."} for _ in range(12)]
        out = self.tmp / "neg_overflow"
        proc = run("create_deck.py", "--plan", self.plan_variant("long_body.json", mutate), "--outdir", out)
        assert proc.returncode == 0, f"create_deck exit {proc.returncode}: {tail(proc)}"
        body_fit = next((r for r in load(out / "change_log.json")[1]["fit"] if r["element"] == "body"), {})
        found = codes(out, "issues.json")
        assert "fit_adjusted" in body_fit or "TEXT_OVERFLOW" in found, f"no fit record: {body_fit} issues={found}"
        return f"12-bullet body fit_adjusted={body_fit.get('fit_adjusted')} issues={found}"

    def case_count_mismatch(self):
        plan = self.plan_variant("bad_count.json", lambda p: p["slide_count"].__setitem__("exact", 5))
        proc = run("create_deck.py", "--plan", plan, "--outdir", self.tmp / "neg_count")
        assert proc.returncode == 1 and "exact requirement" in proc.stderr, f"exit={proc.returncode}: {tail(proc)}"
        return "create_deck exit=1: " + proc.stderr.strip().splitlines()[-1][:90]

    def case_adapt(self):
        from pptx import Presentation
        src, work, out = self.fixtures["templates"] / "starting_deck.pptx", self.tmp / "adapt", self.tmp / "adapt" / "out"
        work.mkdir()
        shutil.copy2(src, work / "starting_deck.pptx")
        prs, lines, specs = Presentation(str(src)), [], []
        for i, s in enumerate(prs.slides, 1):
            body = next(sh.text_frame.text for sh in s.placeholders if sh != s.shapes.title and sh.has_text_frame)
            lines += [f"## Slide {i}", f"Title: {s.shapes.title.text}", "Body:", body.replace("\n", " / "), ""]
            ev = [{"source": "source.md", "section": f"slide {i}", "kind": k, "attribution": "metadata", "quote": q}
                  for k, q in (("metadata", s.shapes.title.text), ("text", body.replace("\n", " / ")))]
            specs.append({"id": f"slide_{i}", "kind": "content", "layout": None, "claim": f"Retitled slide {i}", "title": f"Retitled: {s.shapes.title.text}",
                          "body": None, "elements": [], "evidence": ev,
                          "notes": {"speaker": f"Explain why slide {i} was re-titled; the body is the author's original text.",
                                    "transition": "Continue with the next page.", "qa": "Only titles changed in this revision."}})
        (work / "source.md").write_text("\n".join(lines), encoding="utf-8")
        dump({"case_id": "SELFTEST-ADAPT", "mode": "adapt", "starting_deck": "starting_deck.pptx", "slide_count": {"exact": 5}, "strict_numbers": True,
              "style": {"font_family": "Arial", "title_font_family": "Arial", "title_font_size": 28, "body_font_size": 18, "min_font_size": 12,
                        "source_font_size": 9, "add_slide_numbers": True}, "slides": specs}, work / "deck_plan.json")
        proc = self.rebuild_and_verify(work / "deck_plan.json", out)
        assert proc.returncode == 0, f"verification failures: {codes(out, 'verification.json')[:4]}"
        before, after = Presentation(str(src)), Presentation(str(out / "presentation.pptx"))
        untouched = [sh for sh in before.slides[4].shapes if sh != before.slides[4].shapes.title]
        for sh in untouched:
            match = next((s for s in after.slides[4].shapes if s.name == sh.name), None)
            assert match is not None and match._element.xml == sh._element.xml, f"slide 5 shape {sh.name!r} XML changed"
        assert after.slides[4].shapes.title.text.startswith("Retitled:"), "title not updated"
        return f"verification=pass; {len(untouched)} untouched slide-5 shape(s) byte-identical; titles updated"

    def case_no_render(self):
        out = self.tmp / "out_norender"
        proc = self.run_flow("finish", self.tmp / "work_norender", out, plan=self.fixtures["plan"], skip_render=True)
        assert proc.returncode == 0, f"exit {proc.returncode}: {tail(proc)}"
        ver, res = load(out / "verification.json"), load(out / "result.json")
        assert ver["checks"]["render"] == "skipped_by_development_flag", f"render check={ver['checks'].get('render')}"
        assert ver["status"] == "pass" and res["status"] == "partial" and any("preview unavailable" in l for l in res["limitations"]), \
            f"verification={ver['status']} result={res['status']} limitations={res['limitations']}"
        return "verification=pass (render skipped) result=partial"

    def case_ooxml_fallback(self):
        from pptx import Presentation
        out = self.tmp / "out_ooxml"
        proc = run("ooxml_build.py", "--plan", self.fixtures["plan"], "--outdir", out)
        assert proc.returncode == 0, f"ooxml_build exit {proc.returncode}: {tail(proc)}"
        tc = load(out / "template_check.json")
        assert tc["builder"] == "ooxml-stdlib" and tc["master_parts_unchanged"] and tc["layout_parts_unchanged"], f"template_check={tc}"
        assert len(Presentation(str(out / "presentation.pptx")).slides) == 6, "python-pptx should read 6 slides"
        return "ooxml-stdlib deck opens with python-pptx: 6 slides, template parts unchanged"

    # ---- driver --------------------------------------------------------------------------------
    def execute(self):
        try:
            self.setup()
        except AssertionError as exc:
            self.fixtures["templates_reason"] = f"fixtures unavailable: {exc}"
        for name, method, needs, quick in CASES:
            if self.fixtures.get("input"):
                self.case(name, getattr(self, method), needs, quick)
            else:
                self.skip(name, self.fixtures.get("templates_reason", "fixtures unavailable"))

    def report(self):
        counts = {s: sum(1 for r in self.results if r["status"] == s) for s in ("PASS", "FAIL", "SKIP")}
        verdict = "OK" if counts["FAIL"] == 0 else "FAILED"
        print(f"{verdict} selftest passed={counts['PASS']} failed={counts['FAIL']} skipped={counts['SKIP']}")
        path = Path(self.args.report) if self.args.report else Path.cwd() / "selftest_report.json"
        dump({"verdict": verdict, "passed": counts["PASS"], "failed": counts["FAIL"], "skipped": counts["SKIP"], "python_pptx": HAS_PPTX,
              "poppler": HAS_POPPLER, "skip_render": self.args.skip_render,
              "quick": self.args.quick, "test_templates": str(self.fixtures.get("templates") or self.fixtures.get("templates_reason")),
              "cases": self.results, "workdir": str(self.tmp) if self.args.keep else None}, path)
        print(f"report -> {path.resolve()}")
        return 0 if counts["FAIL"] == 0 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-render", action="store_true", help="no PowerPoint/LibreOffice rendering (render cases are skipped)")
    ap.add_argument("--quick", action="store_true", help="positive cases only")
    ap.add_argument("--report", help="report path (default ./selftest_report.json)")
    ap.add_argument("--keep", action="store_true", help="keep the temp workdir")
    args = ap.parse_args()
    if os.environ.get("DECK_KEEP_TEST") == "1":
        args.keep = True
    suite = Selftest(args)
    try:
        suite.execute()
        return suite.report()
    finally:
        if not args.keep:
            shutil.rmtree(suite.tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
