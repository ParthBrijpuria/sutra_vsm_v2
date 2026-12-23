"""What S3* couldn't check is never a pass: it isn't reworked, the parent or the user decides, and an acceptance shows.
Also: an audit's result stands only while the inputs the work was made from are the same."""

import json

import pytest

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, AuditResult, Contract, CriterionResult, InterfaceSpec, JobSplit
from sutra.core.domain import UnitKind, UnitState
from sutra.core.events import ApprovalKind
from sutra.core.views import InterfaceView
from sutra.vsm.drivers.audit import AuditDriver, join_audits
from sutra.vsm.drivers.control import ReworkDriver
from sutra.vsm.drivers.hold import ACCEPT_UNCHECKED, HoldDriver
from sutra.vsm.manifest import MANIFEST_PATH

from vsm_helpers import FIXED_TS, History, ScriptedRunner, budget, make_view, unit

TOP = unit("u-root", title="Site")
BOSS = unit("u-root", title="Site", kind=UnitKind.VIABLE)
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
AC = [AcceptanceCriterion(id="c1", title="Opens", description="opens"),
      AcceptanceCriterion(id="c2", title="Works on a phone", description="works", check="open it on a phone")]


def d(cls):
    return cls(now=lambda: FIXED_TS)


def res(cid, how="ran", passed=True):
    return CriterionResult(criterion_id=cid, passed=passed, evidence=f"{cid}: looked", how=how)


def audit(uid, *results, passed=True):
    return AuditResult(unit_id=uid, level="unit", passed=passed, summary="checked", results=list(results))


class Unit:
    """One unit's history and files; `run` hands an event to a driver and appends what it returns."""

    def __init__(self, tmp_path, u):
        self.u, self.ws, self.h, self.consumes = u, tmp_path, History(), []
        if u.parent_id:
            self.h.unit(BOSS, kind=UnitKind.VIABLE)
        self.h.unit(u)
        out = tmp_path / u.path / "output"
        out.mkdir(parents=True)
        self.page = out / "index.html"
        self.page.write_text("x")
        (tmp_path / u.path / MANIFEST_PATH).write_text(json.dumps({"summary": "s", "items": [
            {"name": "Page", "type": "document", "entry_point": "output/index.html"}]}))

    def view(self):
        v = make_view(self.u, contract=Contract(id="k", unit_id=self.u.id, goal="g", acceptance=AC, budget=budget()),
                      history=self.h.events, workspace=str(self.ws))
        return v.model_copy(update={"consumes": self.consumes})

    async def run(self, cls, event, *answers):
        runner = ScriptedRunner()
        for a in answers:
            runner.add("audit", a)
        out = await d(cls).handle(event, self.view(), runner)
        self.h.events += [e.model_copy(update={"seq": len(self.h.events) + 1 + i}) for i, e in enumerate(out)]
        self.asked = [c.turn.prompt for c in runner.calls]
        return self.h.events[len(self.h.events) - len(out):]

    def submit(self):
        return self.h.add(ev.DeliverableSubmitted, self.u.id, summary="page", paths=["output/index.html"])

    async def answer(self, **kw):
        ask = next(e for e in reversed(self.h.events) if isinstance(e, ev.ApprovalRequested))
        [again] = await self.run(HoldDriver, self.h.add(ev.ApprovalResolved, None, approval_id=ask.approval_id, **kw))
        return again


UNSURE = (res("c1"), res("c2", "not_possible", passed=True))  # it says it passes: that is overruled


async def asked_the_user(tmp_path) -> tuple[Unit, ev.ApprovalRequested]:
    top = Unit(tmp_path, TOP)
    [done] = await top.run(AuditDriver, top.submit(), audit("u-root", *UNSURE))
    assert not done.result.passed and done.result.headline == "✗ couldn't be checked: Works on a phone"
    [ask] = await top.run(ReworkDriver, done)
    return top, ask


async def test_without_a_parent_the_user_accepts_what_could_not_be_checked_and_the_result_says_so(tmp_path):
    top, ask = await asked_the_user(tmp_path)
    assert isinstance(ask, ev.ApprovalRequested) and ask.kind == ApprovalKind.ESCALATION
    assert "Works on a phone: c2: looked" in ask.detail and ask.tool_input == {"criteria": ["c2"]}
    again = await top.answer(approved=True, choice=ACCEPT_UNCHECKED)
    out = await top.run(AuditDriver, again)
    assert top.asked == []  # no second audit for it
    result = out[0].result
    assert result.passed and result.headline == "✓ 1/2, 1 accepted unchecked"
    assert [r.status for r in result.results] == ["passed", "accepted"]
    assert any(isinstance(e, ev.UnitStateChanged) and e.state == UnitState.DELIVERED for e in out)
    # changed work is checked again: the acceptance was for what the user saw
    top.page.write_text("other")
    [done] = await top.run(AuditDriver, top.submit(), audit("u-root", *UNSURE))
    assert len(top.asked) == 1 and not done.result.passed


async def test_a_newer_check_asks_again_although_the_older_question_is_open(tmp_path):
    top, old = await asked_the_user(tmp_path)
    top.page.write_text("other")  # a change came in before the user answered
    [done] = await top.run(AuditDriver, top.submit(), audit("u-root", *UNSURE))
    [ask] = await top.run(ReworkDriver, done)
    assert isinstance(ask, ev.ApprovalRequested) and ask.approval_id != old.approval_id
    assert await top.run(ReworkDriver, done) == []  # once


@pytest.mark.parametrize("answer", [{"approved": True, "note": "a phone is attached now"}, {"approved": False},
                                    {"approved": True, "choice": "try again", "note": "a phone is attached now"}])
async def test_any_other_answer_checks_again_and_accepts_nothing(tmp_path, answer):
    top, _ = await asked_the_user(tmp_path)
    [done] = await top.run(AuditDriver, await top.answer(**answer), audit("u-root", *UNSURE))
    assert len(top.asked) == 1 and answer.get("note", "") in top.asked[0]
    assert not done.result.passed and not done.repeated
    [ask] = await top.run(ReworkDriver, done)  # still not possible: the user is asked again
    assert isinstance(ask, ev.ApprovalRequested)


async def test_with_a_parent_its_contract_is_reviewed_and_after_the_reviews_the_user_decides(tmp_path):
    fe = Unit(tmp_path, FE)
    [done] = await fe.run(AuditDriver, fe.submit(), audit("u-fe", *UNSURE))
    [asked] = await fe.run(ReworkDriver, done)
    assert isinstance(asked, ev.ContractReviewRequested) and asked.criterion_id == "c2"
    for _ in range(2):
        fe.h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=1, decision="guide", notes="")
    [ask] = await fe.run(ReworkDriver, done)
    assert isinstance(ask, ev.ApprovalRequested) and ACCEPT_UNCHECKED in ask.options


async def test_a_real_failure_goes_first(tmp_path):
    fe = Unit(tmp_path, FE)
    [done] = await fe.run(AuditDriver, fe.submit(), audit("u-fe", res("c2", "not_possible"), res("c1", passed=False)))
    assert done.result.headline == "✗ failed: Opens"
    [rework] = [e for e in await fe.run(ReworkDriver, done) if isinstance(e, ev.ReworkRouted)]
    assert "- [c1] c1: looked\n- [c2] (couldn't be checked; not a fault to fix)" in rework.reason


@pytest.mark.parametrize("parts, status, how", [
    ([res("c1"), res("c1", "not_possible", False)], "unverified", "not_possible"),
    ([res("c1", passed=False), res("c1", "not_possible", False)], "failed", "ran"),
    ([res("c1"), res("c1", "read")], "passed", "read"), ([res("c1"), res("c1")], "passed", "ran"),
    ([res("c1"), res("c1", None)], "passed", None)])
def test_a_criterion_checked_in_parts_is_as_good_as_its_weakest_check(parts, status, how):
    split = JobSplit(axis="kind", reason="big", parts=[{"title": str(i), "brief": ""} for i in range(2)])
    joined = join_audits(["c1"], split, [audit("u-fe", p, passed=p.passed) for p in parts])
    [r] = joined.results
    assert (r.status, r.how, joined.passed) == (status, how, status == "passed")


async def test_an_old_pass_does_not_stand_when_an_input_changed(tmp_path):
    fe = Unit(tmp_path, FE)
    api = tmp_path / "units/root/_interfaces/api.json"
    api.parent.mkdir(parents=True)
    api.write_text("{}")
    spec = InterfaceSpec(id="i-api", name="API", description="", provider="u-be", consumers=["u-fe"],
                         path="units/root/_interfaces/api.json")
    fe.consumes = [InterfaceView(spec=spec, published=True, path=spec.path)]
    ok = audit("u-fe", res("c1"), res("c2"))
    assert (await fe.run(AuditDriver, fe.submit(), ok))[0].result.passed
    await fe.run(AuditDriver, fe.submit())
    assert fe.asked == []  # nothing changed: the last audit stands
    api.write_text('{"total": 1}')
    await fe.run(AuditDriver, fe.submit(), ok)
    assert len(fe.asked) == 1
