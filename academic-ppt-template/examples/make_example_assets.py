#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate a synthetic three-page paper, figure and real PPTX template for testing."""
import argparse
import textwrap
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from pptx import Presentation
from pptx.util import Inches

PAGES = [
    ["Synthetic Study of Structured Retrieval",
     "Research question: Structured retrieval improves evidence coverage in synthetic benchmarks.",
     "Contribution: We introduce a two-stage retrieval method with explicit evidence links.",
     "Method: The retriever ranks passages and the reader selects evidence-linked answers."],
    ["Results",
     "Structured retrieval increases evidence coverage by 12 percentage points over the baseline.",
     "Figure 1. Evidence coverage is 92% for structured retrieval and 80% for the baseline."],
    ["Discussion",
     "Limitation: The evaluation uses only synthetic data and does not establish external validity.",
     "Conclusion: Explicit evidence links improve traceability in this synthetic setting."]
]


def customize_template(path):
    namespace = "http://schemas.openxmlformats.org/drawingml/2006/main"
    ET.register_namespace("a", namespace)
    temp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "ppt/theme/theme1.xml":
                root = ET.fromstring(data)
                accent = root.find(f".//{{{namespace}}}accent1/{{{namespace}}}srgbClr")
                if accent is not None:
                    accent.set("val", "1F6F78")
                for kind in ("majorFont", "minorFont"):
                    for tag, family in (("latin", "Arial"), ("ea", "Microsoft YaHei")):
                        node = root.find(f".//{{{namespace}}}{kind}/{{{namespace}}}{tag}")
                        if node is not None:
                            node.set("typeface", family)
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, data)
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    pdf_path = out / "synthetic_paper.pdf"
    with PdfPages(pdf_path) as pdf:
        for lines in PAGES:
            fig = plt.figure(figsize=(8.27, 11.69))
            fig.text(0.08, 0.94, lines[0], fontsize=18, weight="bold")
            y = 0.88
            for line in lines[1:]:
                fig.text(0.08, y, "\n".join(textwrap.wrap(line, 80)), fontsize=11, va="top")
                y -= 0.16
            if lines[0] == "Results":
                fig.text(0.08, 0.55, "Baseline: 80%    Structured retrieval: 92%", fontsize=14)
            pdf.savefig(fig); plt.close(fig)
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.bar(["Baseline", "Structured"], [80, 92], color=["#8A97A5", "#1F6F78"])
    ax.set_ylim(0, 100); ax.set_ylabel("Evidence coverage (%)")
    ax.set_title("Synthetic result — Figure 1")
    for i, value in enumerate([80, 92]):
        ax.text(i, value + 1, str(value), ha="center")
    fig.tight_layout(); fig.savefig(out / "figure1.png", dpi=160); plt.close(fig)
    prs = Presentation(); prs.slide_width = Inches(13.333333); prs.slide_height = Inches(7.5)
    for index, name in {0: "Academic Title", 1: "Academic Content", 3: "Academic Two Content", 5: "Academic Figure"}.items():
        prs.slide_layouts[index].name = name
    prs.core_properties.title = "Synthetic academic template"
    prs.core_properties.subject = "Development-only template with renamed layouts and custom theme"
    template_path = out / "template.pptx"
    prs.save(str(template_path))
    customize_template(template_path)
    print(f"OK paper={pdf_path} pages=3 template={template_path} figure={out / 'figure1.png'}")


if __name__ == "__main__":
    main()
