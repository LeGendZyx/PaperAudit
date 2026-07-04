import httpx

from paperaudit.detectors.references import (
    check_references,
    doi_exists,
    extract_dois,
    retraction_notices,
)

REAL = "10.1371/journal.pmed.0020124"
FAKE = "10.9999/paperaudit.fake.2026.0001"
RETRACTED = "10.1016/S0140-6736(97)11096-0"


def _mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = request.url.params
        # retraction filter query
        if path == "/works" and params.get("filter", "").startswith("updates:"):
            doi = params["filter"].split("updates:", 1)[1]
            if doi.lower() == RETRACTED.lower():
                return httpx.Response(200, json={"message": {"items": [
                    {"DOI": "10.1016/retraction", "title": ["Retraction"],
                     "update-to": [{"DOI": RETRACTED, "type": "retraction"}]}
                ]}})
            return httpx.Response(200, json={"message": {"items": []}})
        # single work lookups
        if path.startswith("/works/"):
            doi = httpx.URL(request.url).path.split("/works/", 1)[1]
            from urllib.parse import unquote
            doi = unquote(doi)
            if doi.lower() in (REAL.lower(), RETRACTED.lower()):
                return httpx.Response(200, json={"message": {"DOI": doi, "title": ["x"]}})
            return httpx.Response(404, json={})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def _client():
    return httpx.Client(transport=_mock_transport())


def test_extract_dois_dedup_and_trailing_punct():
    text = f"see doi:{REAL}. also {FAKE}, and {REAL} again"
    dois = extract_dois(text)
    assert dois == [REAL, FAKE]


def test_doi_exists_true_false():
    with _client() as c:
        assert doi_exists(REAL, c) is True
        assert doi_exists(FAKE, c) is False


def test_retraction_notice_detected():
    with _client() as c:
        notices = retraction_notices(RETRACTED, c)
        assert notices and notices[0]["type"] == "retraction"
        assert retraction_notices(REAL, c) == []


def test_check_references_flags_fake_and_retracted():
    pages = [
        "Title\nDOI: 10.1234/thispaper.001\nAbstract",  # self DOI (page 1)
        f"References\n[1] doi:{REAL}\n[2] doi:{RETRACTED}\n[3] doi:{FAKE}",
    ]
    findings, scan = check_references(pages, client=_client())
    titles = " ".join(f.title for f in findings)
    assert FAKE in titles           # non-resolving
    assert RETRACTED in titles      # retracted
    assert FAKE in scan.missing
    assert RETRACTED in scan.retracted
