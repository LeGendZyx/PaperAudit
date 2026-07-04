import io

from PIL import Image

from paperaudit.detectors.image_dup import find_duplicate_pairs, scan_images
from paperaudit.ingest.pdf import PaperImage, load_paper
from paperaudit.pipeline import audit


def _mk(png_img: Image.Image, xref: int, pages=None) -> PaperImage:
    buf = io.BytesIO()
    png_img.convert("RGB").save(buf, format="PNG")
    return PaperImage(xref=xref, pages=pages or [1], width=png_img.width,
                      height=png_img.height, png=buf.getvalue())


def _textured(seed: int) -> Image.Image:
    import random
    rng = random.Random(seed)
    img = Image.new("RGB", (200, 200), "white")
    px = img.load()
    for _ in range(4000):
        x, y = rng.randrange(200), rng.randrange(200)
        px[x, y] = (rng.randrange(256), rng.randrange(256), rng.randrange(256))
    return img


def test_detects_mirrored_duplicate():
    base = _textured(1)
    mirrored = base.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    imgs = [_mk(base, 1), _mk(mirrored, 2, pages=[2])]
    pairs = find_duplicate_pairs(imgs)
    assert len(pairs) == 1
    assert pairs[0].transform == "mirror-horizontal"


def test_distinct_images_not_flagged():
    imgs = [_mk(_textured(1), 1), _mk(_textured(999), 2)]
    assert find_duplicate_pairs(imgs) == []


def test_scan_images_severity_high_for_flip():
    base = _textured(7)
    imgs = [_mk(base, 1), _mk(base.transpose(Image.Transpose.FLIP_LEFT_RIGHT), 2)]
    findings, pairs, _ = scan_images(imgs)
    assert pairs
    assert any(f.severity == "high" for f in findings)


def test_demo_pipeline_offline_no_llm(tmp_path):
    from paperaudit import demo
    pdf = tmp_path / "demo.pdf"
    demo.build(str(pdf))

    content = load_paper(str(pdf))
    assert content.n_pages == 3
    assert len(content.images) >= 1  # mirrored dup collapses to shared xref only if identical bytes

    report = audit(str(pdf), use_llm=False, offline=True)
    cats = {f.category for f in report.findings}
    dets = {f.detector for f in report.findings}
    # Deterministic, offline: must catch GRIM, p-value, and the mirrored image.
    assert "grim" in dets
    assert "pvalue" in dets
    assert "image_duplicate" in dets
    assert "statistics" in cats and "image" in cats
    # High-severity anomalies present -> rule-based tier escalates.
    assert report.risk_tier in ("needs_review", "high_concern")
