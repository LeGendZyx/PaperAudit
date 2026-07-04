"""statcheck-style consistency test: recompute p-values from reported test statistics.

For every APA-style result like "t(24) = 2.53, p = .001" we recompute the
two-tailed p-value from the statistic and degrees of freedom, propagate the
rounding uncertainty of both the statistic and the reported p, and flag
results whose reported p cannot be produced by the reported statistic.

A "gross" inconsistency is one that flips the significance decision at
alpha = .05 — the kind that changes a paper's conclusion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from scipy import stats as sps

from ..report.model import Evidence, Finding

_NUM = r"[-−]?\s*\d*\.?\d+"
_P = r"[pP]\s*([<>=≤≥])\s*(0?\.\d+|1\.0*|\d)"

T_RE = re.compile(rf"\bt\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*({_NUM})\s*,\s*{_P}", re.IGNORECASE)
F_RE = re.compile(
    rf"\bF\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*({_NUM})\s*,\s*{_P}"
)
CHI_RE = re.compile(
    rf"(?:χ2|χ²|chi2|chi[-\s]?squared?|Χ2|X²|x²)\s*\(\s*(\d+(?:\.\d+)?)\s*"
    rf"(?:,\s*N\s*=\s*\d+\s*)?\)\s*=\s*({_NUM})\s*,\s*{_P}",
    re.IGNORECASE,
)
R_RE = re.compile(rf"\br\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*({_NUM})\s*,\s*{_P}")
Z_RE = re.compile(rf"\bz\s*=\s*({_NUM})\s*,\s*{_P}", re.IGNORECASE)


@dataclass
class StatTest:
    kind: str  # "t" | "F" | "chi2" | "r" | "z"
    stat: float
    stat_str: str
    df1: float | None
    df2: float | None
    p_op: str  # "=", "<", ">"
    p_str: str
    raw: str
    page: int


def _clean_num(s: str) -> float:
    return float(s.replace("−", "-").replace(" ", ""))


def _decimals(s: str) -> int:
    s = s.strip().replace("−", "-")
    return len(s.split(".", 1)[1]) if "." in s else 0


def extract_stat_tests(text: str, page: int = 1) -> list[StatTest]:
    out: list[StatTest] = []
    for m in T_RE.finditer(text):
        out.append(StatTest("t", _clean_num(m.group(2)), m.group(2), float(m.group(1)), None,
                            _norm_op(m.group(3)), m.group(4), m.group(0), page))
    for m in F_RE.finditer(text):
        out.append(StatTest("F", _clean_num(m.group(3)), m.group(3), float(m.group(1)),
                            float(m.group(2)), _norm_op(m.group(4)), m.group(5), m.group(0), page))
    for m in CHI_RE.finditer(text):
        out.append(StatTest("chi2", _clean_num(m.group(2)), m.group(2), float(m.group(1)), None,
                            _norm_op(m.group(3)), m.group(4), m.group(0), page))
    for m in R_RE.finditer(text):
        out.append(StatTest("r", _clean_num(m.group(2)), m.group(2), float(m.group(1)), None,
                            _norm_op(m.group(3)), m.group(4), m.group(0), page))
    for m in Z_RE.finditer(text):
        out.append(StatTest("z", _clean_num(m.group(1)), m.group(1), None, None,
                            _norm_op(m.group(2)), m.group(3), m.group(0), page))
    return out


def _norm_op(op: str) -> str:
    return {"≤": "<", "≥": ">"}.get(op, op)


def _p_two_tailed(kind: str, stat: float, df1: float | None, df2: float | None) -> float:
    if kind == "t":
        return float(2 * sps.t.sf(abs(stat), df1))
    if kind == "F":
        return float(sps.f.sf(stat, df1, df2))
    if kind == "chi2":
        return float(sps.chi2.sf(stat, df1))
    if kind == "r":
        r = min(abs(stat), 0.999999)
        if df1 is None or df1 <= 0:
            return float("nan")
        t = r * (df1 / (1 - r * r)) ** 0.5
        return float(2 * sps.t.sf(t, df1))
    if kind == "z":
        return float(2 * sps.norm.sf(abs(stat)))
    raise ValueError(kind)


def recompute_p(kind: str, stat_str: str, df1: float | None = None,
                df2: float | None = None) -> tuple[float, float, float]:
    """Return (p_point, p_low, p_high) accounting for rounding of the statistic."""
    stat = _clean_num(stat_str)
    delta = 0.5 * 10 ** (-_decimals(stat_str))
    mag = abs(stat)
    lo_stat = max(mag - delta, 0.0)
    hi_stat = mag + delta
    if kind == "r":
        hi_stat = min(hi_stat, 0.999999)
        lo_stat = min(lo_stat, 0.999999)
    p_point = _p_two_tailed(kind, mag, df1, df2)
    # p decreases as |stat| grows for all supported tests
    p_high = _p_two_tailed(kind, lo_stat, df1, df2)
    p_low = _p_two_tailed(kind, hi_stat, df1, df2)
    return p_point, p_low, p_high


def _reported_interval(op: str, p_str: str) -> tuple[float, float]:
    v = float(p_str)
    if op == "=":
        half = 0.5 * 10 ** (-_decimals(p_str))
        return max(v - half, 0.0), min(v + half, 1.0)
    if op == "<":
        return 0.0, v
    return v, 1.0  # ">"


def _overlaps(a: tuple[float, float], b: tuple[float, float], eps: float = 1e-12) -> bool:
    return a[0] <= b[1] + eps and b[0] <= a[1] + eps


@dataclass
class PCheck:
    test: StatTest
    p_point: float
    p_low: float
    p_high: float
    consistent: bool
    one_tailed_consistent: bool
    gross: bool

    def to_dict(self) -> dict:
        t = self.test
        return {
            "reported": t.raw,
            "kind": t.kind,
            "stat": t.stat,
            "df1": t.df1,
            "df2": t.df2,
            "reported_p": f"{t.p_op} {t.p_str}",
            "recomputed_p_two_tailed": round(self.p_point, 6),
            "p_range_from_rounding": [round(self.p_low, 6), round(self.p_high, 6)],
            "consistent": self.consistent,
            "one_tailed_consistent": self.one_tailed_consistent,
            "decision_error_at_.05": self.gross,
        }


def check_test(t: StatTest) -> PCheck | None:
    try:
        p_point, p_low, p_high = recompute_p(t.kind, t.stat_str, t.df1, t.df2)
    except Exception:
        return None
    if p_point != p_point:  # NaN
        return None
    reported = _reported_interval(t.p_op, t.p_str)
    consistent = _overlaps((p_low, p_high), reported)
    one_tailed = _overlaps((p_low / 2, p_high / 2), reported)

    v = float(t.p_str)
    reported_sig = (t.p_op in ("<", "=") and v <= 0.05)
    reported_nonsig = (t.p_op == ">" and v >= 0.05) or (t.p_op == "=" and v > 0.05)
    gross = (reported_sig and p_low > 0.05) or (reported_nonsig and p_high < 0.05)

    return PCheck(t, p_point, p_low, p_high, consistent, one_tailed, gross)


def scan_text_for_pvalues(pages: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for page_no, text in enumerate(pages, start=1):
        for t in extract_stat_tests(text, page=page_no):
            chk = check_test(t)
            if chk is None or chk.consistent:
                continue
            if chk.one_tailed_consistent:
                findings.append(_finding_from_check(
                    chk, severity="info",
                    title=f"Reported p matches a one-tailed test: {t.raw.strip()}",
                    extra="The reported p is inconsistent two-tailed but matches the "
                          "one-tailed value; acceptable only if a one-tailed test was declared.",
                ))
                continue
            if chk.gross:
                findings.append(_finding_from_check(
                    chk, severity="high",
                    title=f"Decision-flipping p-value error: {t.raw.strip()}",
                    extra="The recomputed p-value is on the other side of alpha = .05 from the "
                          "reported one — this error changes the statistical conclusion.",
                ))
            else:
                findings.append(_finding_from_check(
                    chk, severity="low",
                    title=f"Reported p inconsistent with test statistic: {t.raw.strip()}",
                    extra="Small inconsistencies are often rounding or transcription slips, but "
                          "clusters of them are a known paper-mill / QRP signal.",
                ))
    return findings


def _finding_from_check(chk: PCheck, severity: str, title: str, extra: str) -> Finding:
    t = chk.test
    return Finding(
        detector="pvalue",
        category="statistics",
        severity=severity,
        confidence="certain",
        title=title,
        detail=(
            f"Recomputed two-tailed p from {t.kind}({_fmt_df(t)}) = {t.stat_str.strip()} is "
            f"{chk.p_point:.4g} (range {chk.p_low:.4g}–{chk.p_high:.4g} after rounding of the "
            f"statistic), but the paper reports p {t.p_op} {t.p_str}. {extra}"
        ),
        evidence=[Evidence(kind="computation", description="p-value recomputation",
                           page=t.page, quote=t.raw, data=chk.to_dict())],
        recommendation="Recompute from the reported statistic; if the raw data are available, "
                       "verify which value (statistic or p) is wrong.",
    )


def _fmt_df(t: StatTest) -> str:
    if t.df1 is None:
        return "—"
    if t.df2 is not None:
        return f"{t.df1:g}, {t.df2:g}"
    return f"{t.df1:g}"
