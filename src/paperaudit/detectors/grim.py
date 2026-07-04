"""GRIM test — Granularity-Related Inconsistency of Means (Brown & Heathers, 2016).

When raw data are integer-valued (Likert items, counts), a mean reported from
N observations can only take values k/N for integer k. If the reported mean,
at its reported precision, cannot be produced by any integer sum, it is
arithmetically impossible — regardless of what the data "look like".

The test only has resolving power when N (times items averaged) is smaller
than 10^decimals; beyond that every rounded value is reachable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP

from ..report.model import Evidence, Finding


@dataclass
class GrimResult:
    mean: str
    n: int
    n_items: int
    applicable: bool
    consistent: bool
    possible_sum: int | None = None
    nearest_means: tuple[str, str] | None = None  # closest achievable means below/above

    def to_dict(self) -> dict:
        return {
            "mean": self.mean,
            "n": self.n,
            "n_items": self.n_items,
            "applicable": self.applicable,
            "consistent": self.consistent,
            "possible_sum": self.possible_sum,
            "nearest_means": list(self.nearest_means) if self.nearest_means else None,
        }


def _decimals(value_str: str) -> int:
    value_str = value_str.strip()
    if "." not in value_str:
        return 0
    return len(value_str.split(".", 1)[1])


def _rounds_to(value: Decimal, target: Decimal, d: int) -> bool:
    quantum = Decimal(1).scaleb(-d)
    return any(
        value.quantize(quantum, rounding=mode) == target
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN)
    )


def grim_check(mean: str, n: int, n_items: int = 1) -> GrimResult:
    """Check whether `mean` (as printed, e.g. "2.50") is reachable from n*n_items integers."""
    d = _decimals(mean)
    total = int(n) * int(n_items)
    target = Decimal(mean)
    if total <= 0 or d == 0:
        return GrimResult(mean, n, n_items, applicable=False, consistent=True)
    if total >= 10**d:
        # Grain of achievable means (1/total) is finer than reported precision.
        return GrimResult(mean, n, n_items, applicable=False, consistent=True)

    k0 = int((target * total).to_integral_value(rounding=ROUND_HALF_EVEN))
    for k in range(max(0, k0 - 2), k0 + 3):
        if _rounds_to(Decimal(k) / Decimal(total), target, d):
            return GrimResult(mean, n, n_items, applicable=True, consistent=True, possible_sum=k)

    fmt = f"{{:.{d}f}}"
    below = fmt.format(int((target * total).to_integral_value(rounding="ROUND_FLOOR")) / total)
    above = fmt.format(int((target * total).to_integral_value(rounding="ROUND_CEILING")) / total)
    return GrimResult(
        mean, n, n_items, applicable=True, consistent=False, nearest_means=(below, above)
    )


# Conservative deterministic extraction for the common APA-ish pattern
# "M = 2.50, SD = 0.71, N = 17" (SD optional). Messier formats are left to the
# statistics agent, which can read tables and call grim_check itself.
MEAN_N_RE = re.compile(
    r"\bM\s*=\s*(\d+\.\d+)\s*(?:[,;]?\s*SD\s*=\s*\d+(?:\.\d+)?)?\s*[,;]?\s*[Nn]\s*=\s*(\d+)"
)


def scan_text_for_grim(pages: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for page_no, text in enumerate(pages, start=1):
        for m in MEAN_N_RE.finditer(text):
            mean_str, n_str = m.group(1), m.group(2)
            res = grim_check(mean_str, int(n_str))
            if res.applicable and not res.consistent:
                lo, hi = res.nearest_means or ("?", "?")
                findings.append(
                    Finding(
                        detector="grim",
                        category="statistics",
                        severity="high",
                        confidence="certain",
                        title=f"GRIM: mean {mean_str} is impossible for N = {n_str}",
                        detail=(
                            f"With N = {n_str} integer-valued observations, achievable means "
                            f"step in units of 1/{n_str}. No integer sum rounds to {mean_str}; "
                            f"the closest achievable means are {lo} and {hi}. "
                            "Assumes the underlying items are integer-valued (e.g. Likert or counts)."
                        ),
                        evidence=[
                            Evidence(
                                kind="computation",
                                description="GRIM test result",
                                page=page_no,
                                quote=m.group(0),
                                data=res.to_dict(),
                            )
                        ],
                        recommendation=(
                            "Verify the scale is integer-valued, then request the raw data or an "
                            "erratum; a single typo can explain one inconsistency but clusters "
                            "of them cannot."
                        ),
                    )
                )
    return findings
