import math

from paperaudit.detectors.pvalues import (
    check_test,
    extract_stat_tests,
    recompute_p,
    scan_text_for_pvalues,
)


def test_recompute_t():
    p, lo, hi = recompute_p("t", "2.53", df1=24)
    assert abs(p - 0.0184) < 0.002
    assert lo <= p <= hi


def test_recompute_z():
    p, lo, hi = recompute_p("z", "1.96")
    assert abs(p - 0.05) < 0.01


def test_decision_flipping_flagged_gross():
    # t(28)=1.10 -> p ~ 0.28, but reported p=.002 (significant). Decision error.
    tests = extract_stat_tests("t(28) = 1.10, p = .002")
    assert len(tests) == 1
    chk = check_test(tests[0])
    assert chk is not None
    assert not chk.consistent
    assert chk.gross


def test_consistent_pvalue_not_flagged():
    tests = extract_stat_tests("t(24) = 2.53, p = .018")
    chk = check_test(tests[0])
    assert chk is not None
    assert chk.consistent


def test_p_less_than_consistent():
    # t(100)=5.0 -> p far below .001; "p < .001" is consistent.
    tests = extract_stat_tests("t(100) = 5.00, p < .001")
    chk = check_test(tests[0])
    assert chk.consistent


def test_f_and_chi_and_r_extraction():
    text = "F(2, 45) = 7.02, p = .002 and χ2(3) = 8.1, p = .044 and r(18) = 0.52, p = .018"
    tests = extract_stat_tests(text)
    kinds = {t.kind for t in tests}
    assert {"F", "chi2", "r"} <= kinds


def test_scan_flags_planted_gross_pvalue():
    pages = ["The primary contrast was significant, t(28) = 1.10, p = .002."]
    findings = scan_text_for_pvalues(pages)
    assert any(f.severity == "high" for f in findings)
    assert all(f.confidence == "certain" for f in findings)


def test_one_tailed_note():
    # Construct a case consistent one-tailed only: t(30)=1.70 two-tailed p~.099,
    # one-tailed ~.0495; report p=.05 -> two-tailed inconsistent, one-tailed ok.
    p2, lo, hi = recompute_p("t", "1.70", df1=30)
    assert 0.09 < p2 < 0.11
    tests = extract_stat_tests("t(30) = 1.70, p = .05")
    chk = check_test(tests[0])
    assert not chk.consistent
    assert chk.one_tailed_consistent
