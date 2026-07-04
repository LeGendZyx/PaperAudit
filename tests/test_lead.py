"""The lead reviewer plans which specialists to convene; it must never convene an
unavailable one, and a malformed plan must fall back to convening everyone."""

from __future__ import annotations

from paperaudit.agents.lead import run_lead_planner
from paperaudit.ingest.pdf import PaperContent


class _StubBackend:
    def __init__(self, plan_result):
        self._plan_result = plan_result
        self.seen_user = None

    def plan(self, *, system, user):
        self.seen_user = user
        return dict(self._plan_result)


def _content():
    return PaperContent(path="x.pdf", n_pages=2,
                        pages=["Title\nAbstract: a theoretical proof.", "body"],
                        title_guess="A Proof")


def test_convenes_only_available():
    be = _StubBackend({"convene": ["statistics", "image", "references"], "rationale": "all"})
    plan = run_lead_planner(be, _content(), [], available=["statistics", "references"])
    assert plan["convene"] == ["statistics", "references"]  # image dropped (unavailable)


def test_empty_plan_falls_back_to_all_available():
    be = _StubBackend({"convene": [], "rationale": "none"})
    plan = run_lead_planner(be, _content(), [], available=["statistics"])
    assert plan["convene"] == ["statistics"]


def test_front_matter_is_passed_to_model():
    be = _StubBackend({"convene": ["statistics"], "rationale": "r"})
    run_lead_planner(be, _content(), [], available=["statistics"])
    assert "Abstract: a theoretical proof." in be.seen_user
