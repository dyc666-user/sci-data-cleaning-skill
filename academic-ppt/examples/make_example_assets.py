#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate a synthetic three-page paper, figure and real PPTX template for testing."""
import argparse
import textwrap
from pathlib import Path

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
    prs.core_properties.title = "Synthetic academic template"
    prs.core_properties.subject = "Development-only template with real masters and layouts"
    prs.save(str(out / "template.pptx"))
    print(f"OK paper={pdf_path} pages=3 template={out / 'template.pptx'} figure={out / 'figure1.png'}")


if __name__ == "__main__":
    main()
