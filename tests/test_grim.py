from paperaudit.detectors.grim import grim_check, scan_text_for_grim


def test_grim_impossible_mean():
    # 20 integers averaging to 3.33 is impossible: achievable steps are 1/20 = 0.05.
    res = grim_check("3.33", 20)
    assert res.applicable
    assert not res.consistent
    assert res.nearest_means == ("3.30", "3.35")


def test_grim_possible_mean():
    # 3.35 = 67/20 exactly -> reachable.
    res = grim_check("3.35", 20)
    assert res.applicable
    assert res.consistent


def test_grim_not_applicable_when_n_large():
    # With N=200 and 2 decimals, every rounded value is reachable.
    res = grim_check("3.33", 200)
    assert not res.applicable
    assert res.consistent


def test_grim_integer_mean_not_applicable():
    res = grim_check("3", 20)
    assert not res.applicable


def test_grim_classic_wansink_style():
    # A mean of 2.50 from N=7 is impossible (nearest 2.43 and 2.57).
    res = grim_check("2.50", 7)
    assert res.applicable and not res.consistent


def test_scan_text_finds_planted_grim():
    pages = ["... intervention group (M = 3.33, SD = 0.90, N = 20) ..."]
    findings = scan_text_for_grim(pages)
    assert len(findings) == 1
    assert findings[0].severity == "high"
    assert findings[0].confidence == "certain"
    assert "3.33" in findings[0].title


def test_scan_text_ignores_consistent_mean():
    pages = ["group mean was M = 3.35, N = 20 which is fine"]
    assert scan_text_for_grim(pages) == []
