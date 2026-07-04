"""PDF ingestion: extract per-page text, embedded images, and metadata."""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import fitz  # PyMuPDF
from PIL import Image

MIN_IMAGE_DIM = 32  # ignore tiny decorations at ingest time


@dataclass
class PaperImage:
    xref: int
    pages: list[int]  # 1-based pages where this image object is displayed
    width: int
    height: int
    png: bytes

    @property
    def label(self) -> str:
        return f"img-x{self.xref}(p{','.join(map(str, self.pages))})"

    def pil(self) -> Image.Image:
        return Image.open(io.BytesIO(self.png))


@dataclass
class PaperContent:
    path: str
    n_pages: int
    pages: list[str]  # text per page, index 0 = page 1
    images: list[PaperImage] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    title_guess: str = ""

    @property
    def full_text(self) -> str:
        return "\n".join(self.pages)


def _xref_to_png(doc: fitz.Document, xref: int) -> tuple[bytes, int, int] | None:
    try:
        pix = fitz.Pixmap(doc, xref)
        if pix.n - pix.alpha > 3:  # CMYK etc. -> RGB
            pix = fitz.Pixmap(fitz.csRGB, pix)
        return pix.tobytes("png"), pix.width, pix.height
    except Exception:
        return None


def load_paper(path: str) -> PaperContent:
    doc = fitz.open(path)
    pages: list[str] = []
    by_xref: dict[int, PaperImage] = {}

    for page_no, page in enumerate(doc, start=1):
        pages.append(page.get_text("text"))
        for info in page.get_images(full=True):
            xref = info[0]
            if xref in by_xref:
                if page_no not in by_xref[xref].pages:
                    by_xref[xref].pages.append(page_no)
                continue
            converted = _xref_to_png(doc, xref)
            if converted is None:
                continue
            png, w, h = converted
            if min(w, h) < MIN_IMAGE_DIM:
                continue
            by_xref[xref] = PaperImage(xref=xref, pages=[page_no], width=w, height=h, png=png)

    metadata = {k: v for k, v in (doc.metadata or {}).items() if v}
    title = (metadata.get("title") or "").strip()
    if not title:
        for line in (pages[0] if pages else "").splitlines():
            line = line.strip()
            if len(line) > 8:
                title = line
                break
    doc.close()

    return PaperContent(
        path=path,
        n_pages=len(pages),
        pages=pages,
        images=list(by_xref.values()),
        metadata=metadata,
        title_guess=title or "(untitled)",
    )
