"""Reference verification against Crossref.

Checks, per cited DOI:
  * existence — a DOI that resolves to nothing is either fabricated (an
    LLM-hallucination signature) or badly mangled;
  * retraction status — Crossref exposes the Retraction Watch data via
    `filter=updates:<doi>`: any work that "updates" the cited DOI with type
    retraction / expression of concern.

Also checks whether the *paper itself* (first DOI on page 1, if any) has been
retracted — useful when screening published PDFs.

All network access goes through an injectable httpx.Client so tests can use
httpx.MockTransport.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field

import httpx

from ..report.model import Evidence, Finding

CROSSREF = "https://api.crossref.org"
MAILTO = "paperaudit@example.org"

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")
_TRAIL = ".,;:)]}»'\""


def extract_dois(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in DOI_RE.finditer(text):
        doi = m.group(0).rstrip(_TRAIL)
        if doi.lower() not in seen:
            seen.add(doi.lower())
            out.append(doi)
    return out


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=10.0,
        headers={"User-Agent": f"paperaudit/0.1 (mailto:{MAILTO})"},
        follow_redirects=True,
    )


def doi_exists(doi: str, client: httpx.Client) -> bool | None:
    """True/False, or None on network trouble."""
    url = f"{CROSSREF}/works/{urllib.parse.quote(doi, safe='')}"
    try:
        r = client.get(url)
    except httpx.HTTPError:
        return None
    if r.status_code == 200:
        return True
    if r.status_code == 404:
        return False
    return None


def retraction_notices(doi: str, client: httpx.Client) -> list[dict] | None:
    """Works that update `doi` with a retraction-like type. None on network trouble."""
    url = f"{CROSSREF}/works"
    try:
        r = client.get(url, params={"filter": f"updates:{doi}", "rows": 10})
        if r.status_code != 200:
            return None
        items = r.json().get("message", {}).get("items", [])
    except (httpx.HTTPError, ValueError):
        return None
    notices = []
    for item in items:
        for upd in item.get("update-to", []) or []:
            if upd.get("DOI", "").lower() != doi.lower():
                continue
            utype = (upd.get("type") or "").lower().replace(" ", "_")
            if "retraction" in utype or "concern" in utype or "withdrawal" in utype:
                notices.append({
                    "type": utype,
                    "notice_doi": item.get("DOI"),
                    "notice_title": (item.get("title") or [""])[0],
                })
    return notices


@dataclass
class RefScan:
    checked: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    retracted: dict[str, list[dict]] = field(default_factory=dict)
    self_doi: str | None = None
    self_retracted: list[dict] = field(default_factory=list)
    network_errors: int = 0


def check_references(pages: list[str], client: httpx.Client | None = None,
                     max_dois: int = 25) -> tuple[list[Finding], RefScan]:
    own_client = client is None
    client = client or make_client()
    scan = RefScan()
    findings: list[Finding] = []
    try:
        all_dois = extract_dois("\n".join(pages))[:max_dois]
        first_page_dois = extract_dois(pages[0]) if pages else []
        scan.self_doi = first_page_dois[0] if first_page_dois else None

        # One existence + retraction pass over every distinct DOI. The paper's own
        # DOI is checked too: a non-resolving self-DOI is a (softer) anomaly, and a
        # retracted self-DOI means the paper itself was retracted (highest signal).
        for doi in all_dois:
            is_self = (doi == scan.self_doi)
            scan.checked.append(doi)
            exists = doi_exists(doi, client)
            if exists is None:
                scan.network_errors += 1
                continue
            if not exists:
                scan.missing.append(doi)
                findings.append(_missing_finding(doi, is_self))
                continue
            notices = retraction_notices(doi, client)
            if notices is None:
                scan.network_errors += 1
                continue
            if notices:
                if is_self:
                    scan.self_retracted = notices
                    findings.append(_self_retracted_finding(doi, notices))
                else:
                    scan.retracted[doi] = notices
                    findings.append(_cited_retracted_finding(doi, notices))

        if scan.network_errors and not scan.checked:
            findings.append(_network_note(scan))
        elif scan.network_errors:
            findings.append(_network_note(scan, partial=True))
    finally:
        if own_client:
            client.close()
    return findings, scan


def _missing_finding(doi: str, is_self: bool) -> Finding:
    if is_self:
        return Finding(
            detector="reference",
            category="integrity",
            severity="low",
            confidence="medium",
            title=f"Paper's own DOI does not resolve: {doi}",
            detail=(
                f"Crossref returns 404 for {doi}, printed on page 1 as this paper's DOI. "
                "This is expected for an unindexed preprint, but a made-up DOI string is also "
                "a fabrication signal — confirm the paper is actually registered."
            ),
            evidence=[Evidence(kind="external", description="Crossref lookup 404",
                               page=1, data={"doi": doi})],
            recommendation="Resolve the DOI at doi.org; if it points nowhere, the identifier "
                           "is fabricated or mistyped.",
        )
    return Finding(
        detector="reference",
        category="reference",
        severity="medium",
        confidence="medium",
        title=f"Cited DOI does not resolve: {doi}",
        detail=(
            f"Crossref returns 404 for {doi}. Either the reference is fabricated (a common "
            "signature of undisclosed LLM-generated text) or the DOI was mangled in "
            "typesetting/PDF extraction."
        ),
        evidence=[Evidence(kind="external", description="Crossref lookup 404", data={"doi": doi})],
        recommendation="Search the cited title/authors manually; if the work does not exist at "
                       "all, treat as a fabricated citation.",
    )


def _self_retracted_finding(doi: str, notices: list[dict]) -> Finding:
    return Finding(
        detector="reference",
        category="integrity",
        severity="high",
        confidence="high",
        title="This paper appears to have been retracted or flagged",
        detail=(
            f"Crossref lists update notices of type {', '.join(n['type'] for n in notices)} "
            f"against DOI {doi} (this paper's own DOI, taken from page 1)."
        ),
        evidence=[Evidence(kind="external", description="Crossref update notices",
                           page=1, data={"doi": doi, "notices": notices})],
        recommendation="Confirm the DOI belongs to this paper, then read the retraction "
                       "notice for the stated reason.",
    )


def _cited_retracted_finding(doi: str, notices: list[dict]) -> Finding:
    types = {n["type"] for n in notices}
    is_retraction = any("retraction" in t or "withdrawal" in t for t in types)
    return Finding(
        detector="reference",
        category="reference",
        severity="medium" if is_retraction else "low",
        confidence="high",
        title=f"Cites {'retracted' if is_retraction else 'flagged'} work: {doi}",
        detail=(
            f"The cited work {doi} has update notices ({', '.join(sorted(types))}) in "
            "Crossref/Retraction Watch. Citing retracted work as valid support undermines the "
            "argument and, at scale, signals careless or fabricated referencing."
        ),
        evidence=[Evidence(kind="external", description="Crossref update notices",
                           data={"doi": doi, "notices": notices})],
        recommendation="Check whether the citation acknowledges the retraction; if not, the "
                       "supported claim needs a different source.",
    )


def _network_note(scan: RefScan, partial: bool = False) -> Finding:
    return Finding(
        detector="reference",
        category="reference",
        severity="info",
        confidence="certain",
        title="Reference verification " + ("partially unavailable" if partial else "unavailable"),
        detail=f"{scan.network_errors} Crossref lookups failed (network). "
               "Re-run with connectivity for complete reference checking.",
        recommendation="Re-run online.",
    )
