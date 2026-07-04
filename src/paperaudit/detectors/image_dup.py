"""Image forensics (deterministic pass).

Two independent signals:

1. Cross-image near-duplicates — perceptual hashing over all 8 dihedral
   orientations of every extracted figure. Reused western blots / micrographs
   are the single most common image-integrity problem, and re-use with a flip
   or rotation is a classic manipulation signature (plain re-use can be a
   legitimate "reproduced from Fig. 2" — that judgement is left to the vision
   agent / human).

2. Within-image copy-move — ORB keypoints matched against themselves; a large
   cluster of matches sharing one displacement vector suggests a region was
   duplicated inside the same figure (e.g. cloned bands or cells).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import imagehash
import numpy as np
from PIL import Image

from ..ingest.pdf import PaperImage
from ..report.model import Evidence, Finding

MIN_DIM = 96          # ignore icons / decorations
MAX_LOGO_PAGES = 3    # same object on many pages ~ header/logo
PHASH_STRONG = 4      # hamming distance (64-bit phash)
PHASH_FLAG = 6

_TRANSPOSES: list[tuple[str, int | None]] = [
    ("identity", None),
    ("mirror-horizontal", Image.Transpose.FLIP_LEFT_RIGHT),
    ("mirror-vertical", Image.Transpose.FLIP_TOP_BOTTOM),
    ("rotate-90", Image.Transpose.ROTATE_90),
    ("rotate-180", Image.Transpose.ROTATE_180),
    ("rotate-270", Image.Transpose.ROTATE_270),
    ("transpose", Image.Transpose.TRANSPOSE),
    ("transverse", Image.Transpose.TRANSVERSE),
]


@dataclass
class DupPair:
    a: PaperImage
    b: PaperImage
    distance: int
    transform: str  # orientation of b that matches a

    def to_dict(self) -> dict:
        return {
            "image_a": self.a.label,
            "image_b": self.b.label,
            "hamming_distance": int(self.distance),
            "matching_transform": self.transform,
        }


@dataclass
class CopyMoveHit:
    image: PaperImage
    n_matches: int
    shift: tuple[float, float]

    def to_dict(self) -> dict:
        return {
            "image": self.image.label,
            "matched_keypoints": int(self.n_matches),
            "displacement_px": [round(float(self.shift[0]), 1), round(float(self.shift[1]), 1)],
        }


def _is_analyzable(img: PaperImage) -> bool:
    if min(img.width, img.height) < MIN_DIM:
        return False
    if len(img.pages) > MAX_LOGO_PAGES:
        return False
    try:
        arr = np.asarray(img.pil().convert("L"), dtype=np.float32)
    except Exception:
        return False
    return float(arr.std()) >= 4.0  # skip blank / solid fills


def _hash_variants(img: PaperImage) -> dict[str, imagehash.ImageHash]:
    pil = img.pil().convert("L")
    out = {}
    for name, t in _TRANSPOSES:
        out[name] = imagehash.phash(pil if t is None else pil.transpose(t))
    return out


def find_duplicate_pairs(images: list[PaperImage]) -> list[DupPair]:
    usable = [im for im in images if _is_analyzable(im)]
    variants = {im.xref: _hash_variants(im) for im in usable}
    pairs: list[DupPair] = []
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            a, b = usable[i], usable[j]
            ha = variants[a.xref]["identity"]
            best_name, best_dist = None, 65
            for name, hb in variants[b.xref].items():
                d = ha - hb
                if d < best_dist:
                    best_name, best_dist = name, d
            if best_name is not None and best_dist <= PHASH_FLAG:
                pairs.append(DupPair(a, b, int(best_dist), best_name))
    return pairs


def find_copy_move(img: PaperImage, min_matches: int = 15, min_shift: float = 30.0
                   ) -> CopyMoveHit | None:
    try:
        gray = cv2.cvtColor(np.asarray(img.pil().convert("RGB")), cv2.COLOR_RGB2GRAY)
    except Exception:
        return None
    if min(gray.shape) < 200:
        return None
    orb = cv2.ORB_create(nfeatures=3000, fastThreshold=10)
    kps, des = orb.detectAndCompute(gray, None)
    if des is None or len(kps) < 40:
        return None
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    knn = matcher.knnMatch(des, des, k=3)
    bins: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for group in knn:
        for m in group:
            if m.queryIdx == m.trainIdx or m.distance > 28:
                continue
            p1 = kps[m.queryIdx].pt
            p2 = kps[m.trainIdx].pt
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            if math.hypot(dx, dy) < min_shift:
                continue
            key = (round(dx / 12), round(dy / 12))
            bins.setdefault(key, []).append((dx, dy))
            break
    if not bins:
        return None
    key, hits = max(bins.items(), key=lambda kv: len(kv[1]))
    if len(hits) < min_matches:
        return None
    mean_dx = sum(h[0] for h in hits) / len(hits)
    mean_dy = sum(h[1] for h in hits) / len(hits)
    return CopyMoveHit(img, len(hits), (mean_dx, mean_dy))


def scan_images(images: list[PaperImage]) -> tuple[list[Finding], list[DupPair], list[CopyMoveHit]]:
    findings: list[Finding] = []
    pairs = find_duplicate_pairs(images)
    for p in pairs:
        flipped = p.transform != "identity"
        findings.append(Finding(
            detector="image_duplicate",
            category="image",
            severity="high" if flipped else "medium",
            confidence="certain" if p.distance <= PHASH_STRONG else "high",
            title=(
                f"Figure images are near-identical ({p.transform})"
                if flipped else "Same figure image appears in two places"
            ),
            detail=(
                f"{p.a.label} and {p.b.label} match with perceptual-hash distance "
                f"{p.distance}/64 under transform '{p.transform}'. "
                + ("A mirrored/rotated re-use cannot happen by re-plotting the same data and "
                   "is a classic image-manipulation signature."
                   if flipped else
                   "Identical re-use may be legitimate (e.g. explicitly reproduced panels) — "
                   "check whether both captions claim different experiments.")
            ),
            evidence=[Evidence(kind="image", description="perceptual-hash duplicate pair",
                               page=p.a.pages[0], data=p.to_dict())],
            recommendation="Compare both figures and captions side by side; if they are claimed "
                           "as distinct experiments, request original uncropped images.",
        ))

    hits: list[CopyMoveHit] = []
    for img in images:
        if not _is_analyzable(img):
            continue
        hit = find_copy_move(img)
        if hit is None:
            continue
        hits.append(hit)
        findings.append(Finding(
            detector="copy_move",
            category="image",
            severity="medium",
            confidence="medium",
            title=f"Possible duplicated region inside figure {img.label}",
            detail=(
                f"{hit.n_matches} keypoint pairs inside the same image match under a single "
                f"displacement of ~({hit.shift[0]:.0f}, {hit.shift[1]:.0f}) px, which is what "
                "cloning a region produces. Repetitive natural structure (lanes, grids, text) "
                "can also trigger this — visual confirmation required."
            ),
            evidence=[Evidence(kind="image", description="ORB copy-move cluster",
                               page=img.pages[0], data=hit.to_dict())],
            recommendation="Inspect the figure at high zoom for repeated patches; request the "
                           "original image if duplication is visible.",
        ))
    return findings, pairs, hits
