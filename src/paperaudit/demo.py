"""Generate a synthetic PDF with KNOWN, planted integrity problems.

This is a demo/eval fixture, not a real paper. Every planted anomaly is chosen
so the deterministic detectors have a ground-truth answer to hit:

  1. GRIM-impossible mean:  "M = 3.33, ... N = 20"  (20 integers can't average
     to 3.33 — nearest achievable are 3.30 and 3.35).
  2. Decision-flipping p-value: "t(28) = 1.10, p = .002"  (true two-tailed p is
     ~0.28 — reported significant, actually not).
  3. Mirrored duplicate figure: the same bar chart embedded twice, second copy
     horizontally flipped, captioned as a different experiment.
  4. Fabricated DOI: 10.9999/paperaudit.fake.2026.0001 (won't resolve).
  5. Retracted citation: the (in)famous Wakefield 1998 Lancet DOI, which
     Crossref/Retraction Watch flags as retracted.

Uses only PyMuPDF + Pillow so it runs with the project's own dependencies.
"""

from __future__ import annotations

import io

import fitz
from PIL import Image, ImageDraw

FAKE_DOI = "10.9999/paperaudit.fake.2026.0001"
RETRACTED_DOI = "10.1016/S0140-6736(97)11096-0"  # Wakefield et al., 1998 (retracted)
REAL_DOI = "10.1371/journal.pmed.0020124"        # Ioannidis 2005 (exists, not retracted)


def _bar_chart_png(seed_heights: list[int]) -> bytes:
    W, H = 420, 300
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([50, 20, W - 20, H - 40], outline="black")
    n = len(seed_heights)
    bw = (W - 90) // n
    palette = [(70, 110, 200), (200, 90, 80), (90, 170, 110), (180, 150, 70), (140, 90, 180)]
    for i, h in enumerate(seed_heights):
        x0 = 55 + i * bw + 6
        x1 = x0 + bw - 12
        y0 = (H - 40) - int((h / 100) * (H - 70))
        d.rectangle([x0, y0, x1, H - 40], fill=palette[i % len(palette)], outline="black")
        d.text((x0 + 4, H - 35), f"G{i+1}", fill="black")
    d.text((60, 26), "Response by group (arb. units)", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


PAGE1 = f"""Effect of a Structured Intervention on Self-Reported Wellbeing:
A Randomized Pilot Study

A. Author, B. Researcher, C. Contributor
Institute for Demonstrative Studies

DOI: {FAKE_DOI}

Abstract
We report a randomized pilot (N = 20) evaluating a structured intervention on a
0-5 self-report wellbeing scale. The intervention group showed higher mean
wellbeing (M = 3.33, SD = 0.90, N = 20) than controls. A paired analysis
indicated a significant effect, t(28) = 1.10, p = .002. Effects were robust
across sensitivity analyses, F(2, 45) = 7.02, p = .002, and correlated with
adherence, r(18) = 0.52, p = .018.

1. Introduction
Prior work suggests structured interventions can shift self-reported wellbeing.
Building on foundational methodological critiques [1] and earlier trials [2], we
test this in a small randomized sample.
"""

PAGE2 = f"""2. Methods
Participants (N = 20) were randomized to intervention or control. Wellbeing was
measured on an integer 0-5 Likert item. Analyses used paired t-tests and ANOVA.

3. Results
Wellbeing was higher in the intervention group (M = 3.33, SD = 0.90, N = 20).
The primary contrast was significant, t(28) = 1.10, p = .002. A secondary
one-way ANOVA confirmed group differences, F(2, 45) = 7.02, p = .002. Adherence
correlated with outcome, r(18) = 0.52, p = .018. See Figure 1 and Figure 2.

Figure 1. Wellbeing by group at endpoint.
"""

PAGE3 = f"""Figure 2. Wellbeing by group in the replication cohort (independent sample).

4. Discussion
The intervention shows promise. Limitations include the small pilot sample.

References
[1] Ioannidis JPA. Why most published research findings are false.
    PLoS Med. 2005. doi:{REAL_DOI}
[2] Wakefield AJ, et al. Ileal-lymphoid-nodular hyperplasia and pervasive
    developmental disorder in children. Lancet. 1998. doi:{RETRACTED_DOI}
[3] Author A, Researcher B. A prior pilot of the same intervention.
    J. Demonstr. Stud. 2024. doi:{FAKE_DOI}
"""


def build(out_path: str) -> str:
    doc = fitz.open()
    for text in (PAGE1, PAGE2, PAGE3):
        page = doc.new_page(width=595, height=842)  # A4
        page.insert_textbox(fitz.Rect(56, 56, 539, 786), text, fontsize=10.5,
                            fontname="helv", align=0)

    chart = _bar_chart_png([40, 62, 55])

    # Figure 1 on page 2
    doc[1].insert_image(fitz.Rect(150, 560, 445, 780), stream=chart)

    # Figure 2 on page 3: SAME chart, horizontally mirrored, claimed as independent.
    mirrored = Image.open(io.BytesIO(chart)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    mbuf = io.BytesIO()
    mirrored.save(mbuf, format="PNG")
    doc[2].insert_image(fitz.Rect(150, 120, 445, 340), stream=mbuf.getvalue())

    doc.set_metadata({"title": "Effect of a Structured Intervention on Self-Reported Wellbeing"})
    doc.save(out_path)
    doc.close()
    return out_path


if __name__ == "__main__":
    import sys

    build(sys.argv[1] if len(sys.argv) > 1 else "examples/demo_paper.pdf")
