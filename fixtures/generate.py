"""Generate the shared fixture event streams from the contracts (so they are always valid).

Run:  uv run python fixtures/generate.py
Writes fixtures/events/*.jsonl. Every thread builds and tests against these:
  - small.jsonl      a research report done by the root alone (no split)
  - split.jsonl      a web app: depth-2 split, interfaces, a board conflict, a parent-level audit
                     rejection routed down, a permission prompt, a low-budget signal, a question and
                     a change request routed to an existing unit and a new unit
  - failed.jsonl     a project that runs out of budget and ends Failed with a failure analysis
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, CheckLevel, ProjectStatus, Role, UnitKind, UnitState

OUT = Path(__file__).parent / "events"
T0 = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)


class Stream:
    def __init__(self, project_id: str) -> None:
        self.project_id = project_id
        self.events: list[e.EventBase] = []
        self.t = T0
        self.calls = 0

    def add(self, cls, unit_id: str | None = None, *, dt: float = 2.0, **kw) -> None:
        self.t += timedelta(seconds=dt)
        ev = cls(seq=len(self.events) + 1, ts=self.t, project_id=self.project_id, unit_id=unit_id, **kw)
        self.events.append(ev)

    def call(self, unit_id: str, role: Role, purpose: str, cost: float = 0.02, turns: int = 3, ok: bool = True,
             model: str = "sonnet", error: str = "") -> None:
        self.calls += 1
        cid = f"c{self.calls}"
        self.add(e.AgentCallStarted, unit_id, call_id=cid, role=role, session_id=f"sess-{unit_id}-{role.value}",
                 model=model, purpose=purpose, dt=0.5)
        self.add(e.AgentCallFinished, unit_id, call_id=cid, role=role, ok=ok, cost_usd=cost, turns=turns,
                 duration_ms=int(4000 + 1000 * turns), error=error, dt=4 + turns)
        self.add(e.BudgetConsumed, unit_id, role=role, amount=BudgetBundle(cost_usd=cost, turns=turns, seconds=4 + turns), dt=0.1)

    def write(self, name: str) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / name).open("w", encoding="utf-8", newline="\n") as f:
            for ev in self.events:
                f.write(ev.model_dump_json() + "\n")


def policy(kind: d.PolicyLayerKind, **kw) -> d.Policy:
    return d.Policy(kind=kind, **kw)


ORG = policy(d.PolicyLayerKind.ORGANISATION, rules=["Be honest about uncertainty"], forbidden=["Spend money"])


def crit(i: str, text: str, check: str = "") -> d.AcceptanceCriterion:
    return d.AcceptanceCriterion(id=i, description=text, check=check)


def intake(s: Stream, goal: str, budget: BudgetBundle, identity_text: str) -> None:
    brief = policy(d.PolicyLayerKind.GOAL_BRIEF, scope=goal, forbidden=["Spend money"])
    s.add(e.ProjectCreated, name=goal[:40], goal=goal, workspace=f"C:/work/{s.project_id}", budget=budget,
          goal_brief=brief, organisation_policy=ORG, dt=0)
    s.add(e.UnitCreated, "u-root", parent_id=None, depth=0, title="Root", path="units/root",
          policy=policy(d.PolicyLayerKind.CHILD_IDENTITY, forbidden=["Spend money"]))
    reserve = budget.scaled(0.15)
    s.add(e.BudgetAllocated, "u-root", from_unit_id=None, amount=budget, reserve=reserve)
    s.call("u-root", Role.S5, "intake questions", model="opus", cost=0.05)
    s.add(e.IntakeQuestionsAsked, "u-root", questions=d.IntakeQuestions(questions=[
        d.IntakeQuestion(question="Who is the main audience?", why="Sets tone and depth"),
    ]))
    s.add(e.IntakeAnswered, "u-root", answers=["University students in India"], dt=20)
    s.call("u-root", Role.S5, "identity", model="opus", cost=0.06)
    s.add(e.IdentityProposed, "u-root", identity=d.IdentityStatement(
        tascoi=d.Tascoi(transformation="Goal into deliverable", actors=["Sutra units"], suppliers=["User", "Web"],
                        customers=["User"], owners=["User"], interveners=["Organisation policy"]),
        statement=identity_text))
    s.call("u-root", Role.S4, "activities and complexity drivers", model="opus", cost=0.07)


def small() -> Stream:
    s = Stream("p-small")
    budget = BudgetBundle(cost_usd=2.0, turns=150, seconds=1800)
    intake(s, "Write a one-page report on campus food prices", budget,
           "Transforms public price data into a one-page report for the user, within two hours.")
    analysis = d.S4Analysis(activities=[d.Activity(name="Research", description="Collect prices"),
                                        d.Activity(name="Write", description="Write the report")],
                            drivers=[d.ComplexityDriver.TECHNOLOGY], notes="Small enough for one leaf unit")
    s.add(e.AnalysisRecorded, "u-root", analysis=analysis)
    root_contract = d.Contract(
        id="k-root", unit_id="u-root", goal="Write the report",
        acceptance=[crit("a1", "report.md exists in output/", "test -f output/report.md"),
                    crit("a2", "Cites at least 3 sources")],
        budget=budget)
    s.call("u-root", Role.S3, "first structure")
    s.add(e.DesignProposed, "u-root", analysis=analysis, contract=root_contract, structure=None)
    s.add(e.ApprovalRequested, "u-root", approval_id="ap-design", kind=e.ApprovalKind.DESIGN,
          title="Approve identity and first structure", detail="The root unit does the work itself")
    s.add(e.ApprovalResolved, "u-root", approval_id="ap-design", approved=True, dt=15)
    s.add(e.DesignDecided, "u-root", approved=True)
    s.add(e.ContractSigned, "u-root", contract=root_contract)
    s.add(e.WorkspaceSnapshotted, commit="a1b2c3d", label="intake approved")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.RUNNING)
    s.call("u-root", Role.LEAF, "work", turns=12, cost=0.18)
    s.add(e.ProgressReported, "u-root", text="Collected prices from 5 campuses")
    s.call("u-root", Role.LEAF, "work", turns=8, cost=0.12)
    s.add(e.DeliverableSubmitted, "u-root", summary="Report written", paths=["output/report.md"])
    s.call("u-root", Role.S3_STAR, "audit", cost=0.04)
    s.add(e.AuditCompleted, "u-root", result=d.AuditResult(unit_id="u-root", level="unit", passed=True, summary="All criteria met",
          results=[d.CriterionResult(criterion_id="a1", passed=True, evidence="file exists"),
                   d.CriterionResult(criterion_id="a2", passed=True, evidence="5 sources cited")]))
    s.add(e.CheckRecorded, "u-root", level=CheckLevel.UNIT, passed=True)
    s.add(e.UnitStateChanged, "u-root", state=UnitState.DELIVERED)
    s.add(e.CheckRecorded, "u-root", level=CheckLevel.ROOT, passed=True)
    s.add(e.UnitStateChanged, "u-root", state=UnitState.FINAL)
    s.add(e.DeliverableManifestWritten, "u-root", manifest=d.DeliverableManifest(summary="A one-page report", items=[
        d.DeliverableItem(name="Report", type=d.DeliverableType.DOCUMENT, entry_point="output/report.md")]))
    s.add(e.RunReportWritten, path="output/run-report.md")
    s.add(e.WorkspaceSnapshotted, commit="d4e5f6a", label="final")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.READY)
    return s


def child(title: str, goal: str, budget: BudgetBundle, provides=(), consumes=(), crits=None) -> d.ProposedChild:
    return d.ProposedChild(key=title.lower().replace(" ", "-").replace("&", "and"), title=title, goal=goal, budget=budget, provides=list(provides), consumes=list(consumes),
                           acceptance=crits or [crit("c1", f"{title} works as described")])


def create_children(s: Stream, parent: str, depth: int, kids: list[tuple[str, d.ProposedChild]], parent_path: str) -> None:
    for uid, pc in kids:
        s.add(e.UnitCreated, uid, parent_id=parent, depth=depth, title=pc.title, path=f"{parent_path}/{uid}",
              policy=policy(d.PolicyLayerKind.CHILD_IDENTITY, forbidden=["Spend money"]), dt=0.5)
        s.add(e.BudgetAllocated, uid, from_unit_id=parent, amount=pc.budget, reserve=pc.budget.scaled(0.15), dt=0.2)
        s.add(e.ContractSigned, uid, contract=d.Contract(id=f"k-{uid}", unit_id=uid, goal=pc.goal, acceptance=pc.acceptance,
                                                         budget=pc.budget, provides=pc.provides, consumes=pc.consumes), dt=0.2)


def deliver(s: Stream, uid: str, summary: str, parent_level: bool = True) -> None:
    s.call(uid, Role.LEAF, "work", turns=10, cost=0.15)
    s.add(e.DeliverableSubmitted, uid, summary=summary)
    s.call(uid, Role.S3_STAR, "audit", cost=0.03)
    s.add(e.AuditCompleted, uid, result=d.AuditResult(unit_id=uid, level="unit", passed=True, summary="Criteria met",
          results=[d.CriterionResult(criterion_id="c1", passed=True, evidence="checked")]))
    s.add(e.CheckRecorded, uid, level=CheckLevel.UNIT, passed=True)
    s.add(e.UnitStateChanged, uid, state=UnitState.DELIVERED)


def accept(s: Stream, uid: str) -> None:
    s.add(e.CheckRecorded, uid, level=CheckLevel.PARENT, passed=True, dt=0.3)
    s.add(e.UnitStateChanged, uid, state=UnitState.ACCEPTED, dt=0.2)


def split() -> Stream:
    s = Stream("p-split")
    budget = BudgetBundle(cost_usd=10.0, turns=600, seconds=7200)
    intake(s, "Build an expense-sharing web app for students", budget,
           "Transforms student expense-sharing needs into a working local web app for the user.")
    analysis = d.S4Analysis(activities=[d.Activity(name="Backend", description="API and storage"),
                                        d.Activity(name="Frontend", description="UI"),
                                        d.Activity(name="Settlement", description="Balances and settlement logic")],
                            drivers=[d.ComplexityDriver.TECHNOLOGY])
    s.add(e.AnalysisRecorded, "u-root", analysis=analysis)
    third = BudgetBundle(cost_usd=2.5, turns=150, seconds=1800)
    iface = d.InterfaceSpec(id="i-api", name="REST API schema", description="OpenAPI for expenses",
                            path="units/root/_interfaces/i-api/api.json", provider="u-be", consumers=["u-fe"])
    structure = d.SplitProposal(unit_id="u-root", reason="Backend and frontend need different skills",
                                driver=d.ComplexityDriver.TECHNOLOGY, interfaces=[iface], children=[
        child("Backend", "API, storage and settlement logic", third, provides=["i-api"]),
        child("Frontend", "React UI for groups and expenses", third, consumes=["i-api"]),
    ])
    root_contract = d.Contract(id="k-root", unit_id="u-root", goal="A working expense app",
          acceptance=[crit("r1", "App starts locally and splits an expense", "npm start"),
                      crit("r2", "output/deliverable.json is valid")], budget=budget)
    s.call("u-root", Role.S3, "first structure")
    s.add(e.DesignProposed, "u-root", analysis=analysis, contract=root_contract, structure=structure)
    s.add(e.ApprovalRequested, "u-root", approval_id="ap-design", kind=e.ApprovalKind.DESIGN,
          title="Approve identity and first structure", detail="2 units: Backend, Frontend")
    s.add(e.ApprovalResolved, "u-root", approval_id="ap-design", approved=True, dt=25)
    s.add(e.DesignDecided, "u-root", approved=True)
    s.add(e.ContractSigned, "u-root", contract=root_contract)
    s.add(e.UnitKindChanged, "u-root", kind=UnitKind.VIABLE)
    s.add(e.WorkspaceSnapshotted, commit="1111111", label="intake approved")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.RUNNING)
    create_children(s, "u-root", 1, [("u-be", structure.children[0]), ("u-fe", structure.children[1])], "units/root")
    s.add(e.InterfaceRegistered, "u-root", interface=iface)
    s.add(e.UnitBlocked, "u-fe", waiting_for=["i-api"])

    # Backend proposes a mid-work split (depth 2)
    s.call("u-be", Role.LEAF, "work", turns=6, cost=0.1)
    s.add(e.ProgressReported, "u-be", text="Settlement logic is bigger than expected")
    sub = BudgetBundle(cost_usd=0.9, turns=50, seconds=600)
    prop = d.SplitProposal(unit_id="u-be", reason="Settlement algorithms are a separate specialism",
                           driver=d.ComplexityDriver.TECHNOLOGY, keep_completed_work="Data model done", children=[
        child("API & storage", "REST API and SQLite storage", sub),
        child("Settlement", "Balance and minimal-transfer settlement", sub),
    ])
    s.add(e.SplitProposed, "u-be", proposal=prop, mid_work=True)
    s.call("u-root", Role.S3, "judge split")
    s.add(e.SplitDecided, "u-be", decided_by="u-root", verdict=d.RubricVerdict(verdict=d.Verdict.APPROVE,
          reason="Independent specialism, low coordination cost", scores=[
              d.FactorScore(factor=f, score=4, note="ok") for f in d.RubricFactor]))
    s.add(e.UnitKindChanged, "u-be", kind=UnitKind.VIABLE)
    create_children(s, "u-be", 2, [("u-api", prop.children[0]), ("u-settle", prop.children[1])], "units/root/u-be")

    # Board decision conflict auto-detected, resolved by S2
    s.add(e.BoardDecisionPosted, "u-api", board_of="u-be", decision=d.BoardDecision(id="b1", text="Amounts stored as float rupees", posted_by="u-api"))
    s.add(e.BoardDecisionPosted, "u-settle", board_of="u-be", decision=d.BoardDecision(id="b2", text="Amounts are integer paise", posted_by="u-settle"))
    s.call("u-be", Role.S2, "decision conflict check", model="haiku", cost=0.002, turns=1)
    s.add(e.ConflictRaised, "u-be", detected_by="auto_check", conflict=d.Conflict(id="cf1", description="Float rupees vs integer paise",
          unit_ids=["u-api", "u-settle"], proposed_fix="Use integer paise everywhere"))
    s.add(e.ConflictResolved, "u-be", conflict_id="cf1", resolution="Integer paise everywhere; API converts for display")

    deliver(s, "u-api", "API and storage ready")
    deliver(s, "u-settle", "Settlement implemented")
    s.call("u-be", Role.S3, "integrate", turns=5)
    s.add(e.IntegrationCompleted, "u-be", summary="API uses settlement module")
    s.call("u-be", Role.S3_STAR, "audit integrated")
    # Parent-level rejection routed down to Settlement (Q32)
    s.add(e.AuditCompleted, "u-be", result=d.AuditResult(unit_id="u-be", level="unit", passed=False, summary="Rounding error in 3-way split",
          rework_for=["u-settle"], results=[d.CriterionResult(criterion_id="c1", passed=False, evidence="100 split 3 ways sums to 99")]))
    s.add(e.CheckRecorded, "u-settle", level=CheckLevel.PARENT, passed=False)
    s.add(e.ReworkRouted, "u-be", from_unit_id="u-be", to_unit_id="u-settle", reason="Rounding error in 3-way split")
    s.add(e.UnitStateChanged, "u-settle", state=UnitState.WORKING, reason="Rework from parent audit")
    s.add(e.ReserveDrawn, "u-settle", from_unit_id="u-be", amount=BudgetBundle(cost_usd=0.1, turns=8, seconds=120), reason="rework")
    deliver(s, "u-settle", "Rounding fixed (largest remainder)")
    accept(s, "u-api"); accept(s, "u-settle")
    s.call("u-be", Role.S3_STAR, "audit integrated")
    s.add(e.AuditCompleted, "u-be", result=d.AuditResult(unit_id="u-be", level="unit", passed=True, summary="Backend complete",
          results=[d.CriterionResult(criterion_id="c1", passed=True, evidence="tests pass")]))
    s.add(e.CheckRecorded, "u-be", level=CheckLevel.UNIT, passed=True)
    s.add(e.UnitStateChanged, "u-be", state=UnitState.DELIVERED)
    s.add(e.InterfacePublished, "u-be", interface_id="i-api", path="units/root/_interfaces/i-api/api.json", valid=True)
    s.add(e.UnitUnblocked, "u-fe")

    # Frontend asks to run npm install -> permission prompt
    s.add(e.ApprovalRequested, "u-fe", approval_id="ap-perm", kind=e.ApprovalKind.PERMISSION, title="Run a shell command",
          detail="npm install", tool_name="Bash", tool_input={"command": "npm install"}, options=["once", "unit", "run", "deny"])
    s.add(e.ApprovalResolved, "u-fe", approval_id="ap-perm", approved=True, scope=e.ApprovalScope.RUN, dt=12)
    s.add(e.AlgedonicSignalRaised, "u-fe", signal_id="sig1", trigger=e.AlgedonicTrigger.LOW_BUDGET, detail="Frontend has 8% of its turns left")
    s.add(e.ApprovalRequested, "u-fe", approval_id="ap-sig", kind=e.ApprovalKind.SIGNAL, title="Frontend is low on budget", signal_id="sig1",
          detail="Grant 50 turns from the root reserve?", options=["grant", "deny"])
    s.add(e.ApprovalResolved, "u-fe", approval_id="ap-sig", approved=True, choice="grant", dt=10)
    s.add(e.ReserveDrawn, "u-fe", from_unit_id="u-root", amount=BudgetBundle(cost_usd=0.4, turns=50, seconds=600), reason="signal approved")
    deliver(s, "u-fe", "UI complete")
    accept(s, "u-be"); accept(s, "u-fe")

    # A question while running
    s.add(e.FollowUpReceived, follow_up_id="f1", text="Why integer paise?")
    s.call("u-root", Role.S5, "classify follow-up", model="opus", cost=0.01, turns=1)
    s.add(e.FollowUpClassified, follow_up_id="f1", classification=d.FollowUpClassification(kind=d.FollowUpKind.QUESTION, reason="Asks about a decision"))
    s.add(e.QuestionAnswered, follow_up_id="f1", answer="To avoid floating-point rounding errors in settlement (decision b2).")

    s.call("u-root", Role.S3, "integrate", turns=6)
    s.add(e.IntegrationCompleted, "u-root", summary="App wired together")
    s.call("u-root", Role.S3_STAR, "audit root")
    s.add(e.AuditCompleted, "u-root", result=d.AuditResult(unit_id="u-root", level="root", passed=True, summary="App works",
          results=[d.CriterionResult(criterion_id="r1", passed=True, evidence="started on :5173"),
                   d.CriterionResult(criterion_id="r2", passed=True, evidence="manifest valid")]))
    for uid in ["u-root", "u-be", "u-fe", "u-api", "u-settle"]:
        s.add(e.CheckRecorded, uid, level=CheckLevel.ROOT, passed=True, dt=0.1)
        s.add(e.UnitStateChanged, uid, state=UnitState.FINAL, dt=0.1)
    s.add(e.DeliverableManifestWritten, "u-root", manifest=d.DeliverableManifest(summary="Expense-sharing web app", items=[
        d.DeliverableItem(name="Expense app", type=d.DeliverableType.WEB_APP, entry_point="output/app",
                          setup_steps=["npm install"], serve_command="npm run dev", run_command="npm run dev"),
        d.DeliverableItem(name="Settlement CLI", type=d.DeliverableType.SCRIPT, entry_point="output/settle.py",
                          run_command="python output/settle.py --demo")]))
    s.add(e.RunReportWritten, path="output/run-report.md")
    s.add(e.WorkspaceSnapshotted, commit="2222222", label="final")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.READY)

    # Change request: dark mode -> existing Frontend; CSV export -> new unit
    s.add(e.FollowUpReceived, follow_up_id="f2", text="Add dark mode and CSV export", dt=60)
    s.call("u-root", Role.S5, "classify follow-up", model="opus", cost=0.01, turns=1)
    s.add(e.FollowUpClassified, follow_up_id="f2", classification=d.FollowUpClassification(kind=d.FollowUpKind.CHANGE_REQUEST, reason="Asks for new work"))
    s.add(e.ChangeRequestQueued, change_request_id="cr1", follow_up_id="f2", text="Add dark mode and CSV export", position=1)
    s.add(e.ApprovalRequested, "u-root", approval_id="ap-cr1", kind=e.ApprovalKind.CHANGE_REQUEST, title="Approve change request", change_request_id="cr1",
          detail="Dark mode -> Frontend; CSV export -> new unit. Top-up: medium")
    s.add(e.ApprovalResolved, "u-root", approval_id="ap-cr1", approved=True, dt=8)
    s.add(e.BudgetToppedUp, "u-root", amount=BudgetBundle(cost_usd=3.0, turns=200, seconds=2400), change_request_id="cr1")
    s.add(e.WorkspaceSnapshotted, commit="3333333", label="change request cr1 start")
    s.add(e.ChangeRequestStarted, change_request_id="cr1")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.RUNNING)
    s.call("u-root", Role.S4, "impact analysis", model="opus")
    s.call("u-root", Role.S3, "route change")
    s.add(e.ChangeRouted, change_request_id="cr1", route=d.ChangeRoute(at_unit_id="u-root", to_existing_child="u-fe", reason="Dark mode is UI work"))
    cpc = child("CSV export", "Export a group's expenses as CSV", BudgetBundle(cost_usd=1.0, turns=60, seconds=900))
    s.add(e.ChangeRouted, change_request_id="cr1", route=d.ChangeRoute(at_unit_id="u-root", new_child=cpc, reason="No existing unit owns exports"))
    create_children(s, "u-root", 1, [("u-csv", cpc)], "units/root")
    s.add(e.UnitStateChanged, "u-fe", state=UnitState.WORKING, reason="Change request cr1")
    s.add(e.UnitStateChanged, "u-root", state=UnitState.WORKING, reason="Change request cr1")
    deliver(s, "u-fe", "Dark mode added")
    deliver(s, "u-csv", "CSV export added")
    accept(s, "u-fe"); accept(s, "u-csv")
    s.call("u-root", Role.S3_STAR, "audit root")
    s.add(e.AuditCompleted, "u-root", result=d.AuditResult(unit_id="u-root", level="root", passed=True, summary="Change complete",
          results=[d.CriterionResult(criterion_id="r1", passed=True, evidence="dark mode toggle and CSV work")]))
    for uid in ["u-root", "u-fe", "u-csv"]:
        s.add(e.CheckRecorded, uid, level=CheckLevel.ROOT, passed=True, dt=0.1)
        s.add(e.UnitStateChanged, uid, state=UnitState.FINAL, dt=0.1)
    s.add(e.WorkspaceSnapshotted, commit="4444444", label="change request cr1 end")
    s.add(e.ChangeRequestCompleted, change_request_id="cr1")
    s.add(e.ProjectStatusChanged, status=ProjectStatus.READY)
    return s


def failed() -> Stream:
    s = Stream("p-failed")
    budget = BudgetBundle(cost_usd=1.0, turns=60, seconds=900)
    intake(s, "Build a full food-delivery marketplace", budget,
           "Transforms restaurant menus and student orders into a working marketplace prototype.")
    analysis = d.S4Analysis(activities=[d.Activity(name="Marketplace", description="Everything")], drivers=[d.ComplexityDriver.MARKET])
    s.add(e.AnalysisRecorded, "u-root", analysis=analysis)
    root_contract = d.Contract(id="k-root", unit_id="u-root", goal="A marketplace prototype",
          acceptance=[crit("m1", "Orders can be placed end to end")], budget=budget)
    s.add(e.DesignProposed, "u-root", analysis=analysis, contract=root_contract, structure=None)
    s.add(e.DesignDecided, "u-root", approved=True, dt=10)
    s.add(e.ContractSigned, "u-root", contract=root_contract)
    s.add(e.ProjectStatusChanged, status=ProjectStatus.RUNNING)
    for _ in range(3):
        s.call("u-root", Role.LEAF, "work", turns=15, cost=0.25)
    s.add(e.SplitProposed, "u-root", proposal=d.SplitProposal(unit_id="u-root", reason="Too big for one unit",
          driver=d.ComplexityDriver.TECHNOLOGY, children=[child("Orders", "Ordering", BudgetBundle(cost_usd=0.5, turns=30, seconds=300)),
                                                          child("Restaurants", "Menus", BudgetBundle(cost_usd=0.5, turns=30, seconds=300))]), mid_work=True)
    s.add(e.AlgedonicSignalRaised, "u-root", signal_id="sig1", trigger=e.AlgedonicTrigger.LIMIT_EXCEEDED,
          detail="The split needs more budget than the root has left")
    s.add(e.ApprovalRequested, "u-root", approval_id="ap-sig", kind=e.ApprovalKind.SIGNAL, title="Not enough budget to split", signal_id="sig1",
          detail="Add budget or stop", options=["add budget", "stop"])
    s.add(e.ApprovalResolved, "u-root", approval_id="ap-sig", approved=False, choice="stop", dt=30)
    s.call("u-root", Role.S4, "failure analysis", model="opus")
    s.add(e.FailureAnalysed, "u-root", analysis=d.FailureAnalysis(failed_unit_ids=["u-root"],
          cause="The budget ran out before ordering could be built; a split was needed but unaffordable.",
          completed_unit_ids=[], suggestions=[
              d.SuggestedFix(title="Raise the budget to Medium", change_request="Continue with a medium budget top-up"),
              d.SuggestedFix(title="Narrow the scope", change_request="Build only ordering from one restaurant"),
          ]))
    s.add(e.ProjectStatusChanged, status=ProjectStatus.FAILED, reason="Budget exhausted")
    return s


if __name__ == "__main__":
    for name, fn in [("small.jsonl", small), ("split.jsonl", split), ("failed.jsonl", failed)]:
        stream = fn()
        stream.write(name)
        print(f"{name}: {len(stream.events)} events")
    (OUT / "README.md").write_text(
        "Generated by `uv run python fixtures/generate.py` from sutra.core. Do not edit by hand.\n", encoding="utf-8")
    print(json.dumps({"ok": True}))
