#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_deck_plan.py — scaffold deck_plan.json from the case, the input inventory
and (optionally) the extracted figures. Pure standard library.

The scaffold gets every mechanical decision right once — mode (create / adapt /
migrate), real template layouts by role, theme fonts that exist on this machine,
the font-size ladder, slide-count constraints, figure boxes with captions, and a
per-slide skeleton — so the agent only writes the scientific content: claim,
title, body, evidence quotes and speaker notes. The scaffold is NOT an answer.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

CJK = re.compile(r"[一-鿿぀-ヿ]")
LATIN_FALLBACKS = ["arial", "calibri", "liberation sans", "dejavu sans", "helvetica", "times new roman"]
CJK_FALLBACKS = ["microsoft yahei", "微软雅黑", "simhei", "noto sans cjk sc", "source han sans sc", "noto sans sc",
                 "wenquanyi zen hei", "pingfang sc", "simsun", "宋体"]


def walk_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{prefix}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{prefix}[{i}]")


def find_case_id(case):
    for key in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and isinstance(case.get(key), (str, int)):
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


def slide_count_hints(texts):
    hints = {}
    for text in texts:
        for m in re.finditer(r"(?:保持|共|still|keep(?:ing)?|of)\s*(\d{1,2})\s*(?:张|页|slides?)", text, re.I):
            hints.setdefault("target", int(m.group(1)))
        for m in re.finditer(r"(?:exactly|恰好|正好|exact|共|总计|no more than|at most|不超过|至多|最多|约|about|around|目标|target)\D{0,12}?(\d{1,2})\s*(?:张|页|slides?)", text, re.I):
            if re.search(r"(exactly|恰好|正好|exact)", m.group(0), re.I):
                hints.setdefault("exact", int(m.group(1)))
            elif re.search(r"(at most|不超过|至多|最多|no more than)", m.group(0), re.I):
                hints.setdefault("max", int(m.group(1)))
            else:
                hints.setdefault("target", int(m.group(1)))
        for m in re.finditer(r"(\d{1,2})\s*[-–~到至]\s*(\d{1,2})\s*(?:张|页|slides?)", text, re.I):
            hints.setdefault("min", int(m.group(1))); hints.setdefault("max", int(m.group(2)))
        for m in re.finditer(r"(?:at least|不少于|至少|minimum of)\D{0,8}(\d{1,2})\s*(?:张|页|slides?)(?!\s*(?:引用|使用|包含|呈现|有|of\s+(?:which|them)|with|that|containing))", text, re.I):
            hints.setdefault("min", int(m.group(1)))
    return hints


def pick_font(theme_fonts, role, script, installed, language):
    """Theme font if installed, else an installed fallback. Returns (family, note)."""
    want = (theme_fonts.get(role) or {}).get(script)
    if not want and script == "latin":
        want = (theme_fonts.get(role) or {}).get("latin")
    if not want and script == "ea" and language != "zh":
        want = (theme_fonts.get(role) or {}).get("latin")
    if want and (not installed or want.lower() in installed):
        return want, "theme font"
    if want:
        note = f"theme font {want!r} is not installed here; substituted"
    else:
        note = "template theme declares no font for this script; fallback chosen"
    pool = CJK_FALLBACKS if script == "ea" else LATIN_FALLBACKS
    if language == "zh" and script == "latin":
        pool = ["arial", "calibri", "times new roman"] + CJK_FALLBACKS
    for cand in pool:
        if not installed or cand in installed:
            return cand, note
    return (want or "Arial"), note + " (no verified installed font)"


def language_of(texts):
    text = " ".join(texts)[:20000]
    cjk = len(CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "zh" if cjk > 0.15 * max(1, latin) and cjk > 20 else "en"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--figures", help="figures.json from extract_figures.py (optional)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="auto", choices=["auto", "create", "adapt", "migrate"])
    ap.add_argument("--slides", type=int, help="override slide count for create/migrate")
    args = ap.parse_args()
    try:
        case = json.loads(Path(args.case).read_text(encoding="utf-8-sig"))
        inv = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    figures = {"figures": []}
    if args.figures and Path(args.figures).is_file():
        try:
            figures = json.loads(Path(args.figures).read_text(encoding="utf-8"))
        except Exception:
            figures = {"figures": []}
    files = inv.get("files", {})
    pptx = {rel: meta for rel, meta in files.items() if meta.get("kind") == "pptx"}
    texts = [v for _, v in walk_strings(case)] + [inv.get("task_md") or ""]
    joined = " ".join(texts).lower()
    language = language_of(texts)
    notes = []

    template_rel = next((r for r in pptx if re.search(r"template|模板", r, re.I)), None)
    starting_rel = next((r for r in pptx if re.search(r"starting|deck|起始|原稿|existing|source_deck|old", r, re.I)), None)
    if template_rel is None and starting_rel is None and pptx:
        only = next(iter(pptx))
        adapt_hint = re.search(r"(adapt|starting[_ ]deck|edit|修改|改稿|在此基础上|起始|迁移|migrate|re-?template|套用新模板)", joined)
        if adapt_hint and pptx[only].get("slide_count"):
            starting_rel = only
        else:
            template_rel = only
    if template_rel is None and starting_rel is not None and re.search(r"(migrate|迁移|new template|新模板|套用)", joined):
        notes.append("Task describes migration onto a new template but only one PPTX was found; it is treated as the starting deck (adapt).")

    mode = args.mode
    if mode == "auto":
        mode = "migrate" if (template_rel and starting_rel) else ("adapt" if starting_rel else "create")
    if mode == "adapt" and not starting_rel:
        starting_rel = template_rel or (next(iter(pptx)) if pptx else None)
    if mode in ("create", "migrate") and not template_rel:
        template_rel = next((r for r in pptx if r != starting_rel), None) or (next(iter(pptx)) if pptx else None)
        if template_rel == starting_rel and mode == "migrate":
            mode = "adapt"
    if mode == "migrate" and template_rel == starting_rel:
        mode = "adapt"
    source_rel = starting_rel if mode == "adapt" else template_rel
    if source_rel is None:
        print("ERROR: no PPTX template or starting deck found in the inventory", file=sys.stderr)
        return 1
    src = pptx[source_rel]
    roles = src.get("roles", {})
    layouts = {lay["index"]: lay for lay in src.get("layouts", [])}
    slide_w, slide_h = src.get("slide_width_inches") or 13.333, src.get("slide_height_inches") or 7.5
    installed = set(inv.get("fonts_available") or [])
    theme_fonts = src.get("theme_fonts") or {}
    colors = src.get("theme_colors") or {}
    title_font, n1 = pick_font(theme_fonts, "majorFont", "latin", installed, language)
    body_font, n2 = pick_font(theme_fonts, "minorFont", "latin", installed, language)
    ea_title, n3 = pick_font(theme_fonts, "majorFont", "ea", installed, language)
    ea_body, n4 = pick_font(theme_fonts, "minorFont", "ea", installed, language)
    for n in (n1, n2, n3, n4):
        if "theme font" not in n and n not in notes:
            notes.append(n)
    big = (slide_h or 7.5) >= 7.0
    content_layout = layouts.get(roles.get("content", 1), {})
    title_h = max((ph.get("h") or 0 for ph in content_layout.get("placeholders", []) if ph.get("type") == "title"), default=1.2)
    title_size = (30 if big else 24) if title_h >= 1.0 else (24 if big else 20)
    style = {
        "font_family": body_font, "title_font_family": title_font,
        "font_family_ea": ea_body, "title_font_family_ea": ea_title,
        "title_font_size": title_size, "body_font_size": 18 if big else 16,
        "caption_font_size": 12, "min_font_size": 12 if big else 11, "source_font_size": 9,
        "body_space_after": 8, "line_spacing": 1.1,
        "accent_color": colors.get("accent1", "1F6F78"), "title_color": colors.get("dk1", "1F2937"),
        "body_color": colors.get("dk1", "1F2937"), "source_color": "595959",
        "add_slide_numbers": mode != "adapt", "language": language,
        "ladder": f"title {title_size} (title placeholder height {title_h}in) · section 26 · body 18/16 · caption 12 · source 9 (points; lower only inside min_font_size)",
    }
    hints = slide_count_hints(texts)
    sc = case.get("slide_count") if isinstance(case, dict) else None
    if isinstance(sc, dict):
        for k in ("exact", "min", "max"):
            if isinstance(sc.get(k), int):
                hints[k] = sc[k]
    elif isinstance(sc, int):
        hints["exact"] = sc
    existing_slides = src.get("slides", []) if mode == "adapt" else (pptx[starting_rel].get("slides", []) if (mode == "migrate" and starting_rel) else [])
    if mode == "adapt":
        constraints = {"exact": src.get("slide_count")}
        notes.append(f"adapt 模式：页数锁定为起始 deck 的 {constraints['exact']} 页，一页计划对应一页现有页。")
    else:
        constraints = {k: v for k, v in hints.items() if k in ("exact", "min", "max")}
        if args.slides:
            constraints = {"exact": args.slides}
        elif "exact" not in constraints and "max" not in constraints:
            constraints["target"] = hints.get("target") or (len(existing_slides) if existing_slides else 10)
        notes.append("页数约束来自任务书：" + json.dumps(constraints, ensure_ascii=False) + "（target 为建议值，exact/min/max 为硬约束）。")

    def content_box_for(layout_idx):
        cb = (src.get("content_boxes") or {}).get(str(layout_idx))
        if cb:
            return cb
        from pptx_profile import content_box
        return content_box(layouts.get(layout_idx, {"placeholders": []}), slide_w, slide_h)

    fig_list = [f for f in figures.get("figures", []) if f.get("label")]
    fig_by_label = {}
    for f in fig_list:
        fig_by_label.setdefault(f["label"], f)

    def figure_elements(fig, box, caption_lines=1):
        """Image element (contain-fit) + native caption inside `box`."""
        cap_h = 0.5 * caption_lines
        return [
            {"type": "image", "name": fig["label"].replace(" ", ""), "path": str((Path(args.figures).resolve().parent / fig.get("png", "")) if fig.get("png") else ""),
             "x": round(box["x"], 3), "y": round(box["y"], 3), "w": round(box["w"], 3), "h": round(box["h"] - cap_h, 3),
             "ref": fig["label"], "alt_text": f"{fig['label']}: {clean_caption(fig)[:160]}", "caption": None},
            {"type": "text", "name": "FigureCaption", "x": round(box["x"], 3), "y": round(box["y"] + box["h"] - cap_h, 3),
             "w": round(box["w"], 3), "h": round(cap_h, 3), "font_size": style["caption_font_size"], "italic": True,
             "color": style["source_color"], "paragraphs": [{"text": f"{fig['label']}. {clean_caption(fig)[:110]} (p. {fig.get('page')})",
                                                              "font_size": style["caption_font_size"], "italic": True}]},
        ]

    def split_box(cb, image_share=0.55):
        """Left text column / right figure column inside the content box."""
        img_w = round(cb["w"] * image_share, 3)
        left_w = round(cb["w"] - img_w - 0.25, 3)
        return ({"x": cb["x"], "y": cb["y"], "w": left_w, "h": cb["h"]},
                {"x": round(cb["x"] + left_w + 0.25, 3), "y": cb["y"], "w": img_w, "h": cb["h"]})

    specs = []
    if mode == "adapt":
        for s in existing_slides:
            specs.append({"id": f"slide_{s['index']}", "kind": "content", "layout": None,
                          "title": "", "claim": "", "body": None, "elements": [], "evidence": [],
                          "notes": {"speaker": "", "transition": "", "qa": ""},
                          "existing": {"layout": s.get("layout"),
                                       "title": next((sh["text"] for sh in s.get("shapes", []) if sh.get("ph") and sh["ph"]["type"] == "title" and sh.get("text")), ""),
                                       "body": " / ".join(sh["text"][:160] for sh in s.get("shapes", []) if sh.get("ph") and sh["ph"]["type"] == "body" and sh.get("text"))[:600],
                                       "notes": s.get("notes", ""), "pictures": sum(1 for sh in s.get("shapes", []) if sh.get("image"))},
                          "free_box": pptx_profile_free_box(s, slide_w, slide_h) if s.get("shapes") else None,
                          "_scaffold_note": "adapt：只更新 title/body/notes/evidence，新增元素放入 free_box；未声明的现有 shape 保持不动"})
    else:
        target = constraints.get("exact") or constraints.get("target") or 10
        target = max(4, min(30, int(target)))
        kinds = ["title"]
        if target >= 9:
            kinds.append("outline")
        kinds += ["background", "method"]
        n_results = max(1, min(len(fig_list) or 2, target - len(kinds) - 2))
        kinds += ["results"] * n_results
        kinds += ["discussion", "conclusion"]
        while len(kinds) < target:
            kinds.insert(max(2, len(kinds) - 2), "results" if fig_list else "content")
        kinds = kinds[:target]
        if "min" in constraints and len(kinds) < constraints["min"]:
            kinds += ["content"] * (constraints["min"] - len(kinds))
        fig_i = 0
        for i, kind in enumerate(kinds, 1):
            if kind == "title":
                lay = roles.get("title", 0)
            elif kind == "outline":
                lay = roles.get("two_content", roles.get("content", 1))
            elif kind == "results":
                lay = roles.get("content", 1)  # 图文页用内容版式 + body_box/元素分区；有带图占位符的版式时可改为该版式
            elif kind == "conclusion":
                lay = roles.get("section", roles.get("content", 1)) if target <= 6 else roles.get("content", 1)
            else:
                lay = roles.get("content", 1)
            spec = {"id": f"{kind}_{i}", "kind": kind, "layout": layouts.get(lay, {}).get("name", lay), "title": "", "claim": "",
                    "body": [], "elements": [], "evidence": [], "notes": {"speaker": "", "transition": "", "qa": ""}}
            if kind == "title":
                spec["use_subtitle"] = True
            if layouts.get(lay, {}).get("role") == "two_content":
                spec["body_right"] = []
            if kind == "title":
                spec["use_subtitle"] = True
            if layouts.get(lay, {}).get("role") == "two_content":
                spec["body_right"] = []
            cb = content_box_for(lay)
            if kind == "results" and fig_list and fig_i < len(fig_list):
                fig = fig_list[fig_i]; fig_i += 1
                left, right = split_box(cb)
                spec["body_box"] = left
                spec["elements"] = figure_elements(fig, right)
                spec["figure_hint"] = {"label": fig["label"], "page": fig.get("page"), "caption": (fig.get("caption") or "")[:200], "confidence": fig.get("confidence")}
            elif kind in ("background", "method", "discussion", "conclusion", "outline") and cb:
                spec["body_box"] = None  # use the layout's own body placeholder
            specs.append(spec)
        notes.append("create 骨架：title → [outline] → background → method → results×n（已预置论文原图与图注）→ discussion → conclusion；可按论文主线调整 kind/layout。")
        if fig_list:
            notes.append("可用论文原图：" + ", ".join(f"{f['label']}(p.{f.get('page')}, {f.get('confidence')})" for f in fig_list) + "；引用时 evidence.ref 与图注编号一致。")
        elif pptx and mode == "create":
            notes.append("未提取到论文原图：结果页用原生表格/文字呈现数据，并在 uncertainty 中说明图表不可得。")

    plan = {
        "case_id": str(find_case_id(case) or "UNKNOWN_CASE"),
        "mode": mode, ("starting_deck" if mode == "adapt" else "template"): src["path"],
        "slide_count": constraints, "style": style, "strict_numbers": True, "language": language,
        "slides": specs,
    }
    if mode == "migrate" and starting_rel:
        plan["content_source"] = {"starting_deck": pptx[starting_rel]["path"], "slide_count": pptx[starting_rel].get("slide_count"),
                                  "slides": [{"index": s["index"], "layout": s.get("layout"),
                                              "title": next((sh["text"] for sh in s.get("shapes", []) if sh.get("ph") and sh["ph"]["type"] == "title" and sh.get("text")), ""),
                                              "body": " / ".join(sh["text"][:200] for sh in s.get("shapes", []) if sh.get("ph") and sh["ph"]["type"] == "body" and sh.get("text"))[:800]}
                                             for s in pptx[starting_rel].get("slides", [])]}
        notes.append("migrate 模式：内容来自 content_source.starting_deck，页面在指定模板上新建；逐页保留来源定位。")
    plan["figures_available"] = [{"label": f["label"], "page": f.get("page"), "png": f.get("png"), "confidence": f.get("confidence")} for f in fig_list]
    plan["notes"] = notes + [
        "脚手架由 make_deck_plan.py 生成，不是答案：填写每页 claim/title/body/evidence/notes 后运行 run.py --stage finish。",
        "evidence 每条含 source、物理页码 page、section、ref（Figure/Table 编号）、kind、attribution(own/prior_work/supplement/metadata) 和逐字 quote。",
        "正文数字必须能在本页 evidence 的 quote 中找到；图注编号与 evidence.ref 一致。",
    ]
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK scaffold -> {out} mode={mode} slides={len(specs)} layouts={len(layouts)} figures={len(fig_list)} language={language}")
    return 0


def clean_caption(fig):
    """Caption text without its own 'Figure N.' label (the builder adds the label)."""
    cap = re.sub(r"^\s*(?:Figure|Fig\.?|图)\s*\d+[A-Za-z]?\s*[.:：|—–-]?\s*", "", (fig.get("caption") or "").strip(), flags=re.I)
    return cap.strip()


def clean_caption(fig):
    """Caption text without its own 'Figure N.' label (the builder adds the label)."""
    cap = re.sub(r"^\s*(?:Figure|Fig\.?|图)\s*\d+[A-Za-z]?\s*[.:：|—–-]?\s*", "", (fig.get("caption") or "").strip(), flags=re.I)
    return cap.strip()


def pptx_profile_free_box(slide_summary, slide_w, slide_h):
    try:
        from pptx_profile import free_box, EMU_PER_INCH
        shapes = [{"geometry": {k: int(v * EMU_PER_INCH) for k, v in sh["geometry"].items() if v is not None},
                   "text": sh.get("text"), "image": sh.get("image"), "table": sh.get("table")}
                  for sh in slide_summary.get("shapes", []) if sh.get("geometry")]
        return free_box(shapes, slide_w, slide_h)
    except Exception:
        return None


if __name__ == "__main__":
    sys.exit(main())
