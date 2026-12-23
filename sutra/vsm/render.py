"""Turning documents into prompt text.

Rule (ADR 0002): anything rendered for a leaf unit's prompt must come from the unit's own
contract, policy and budget, or from S2's `ChildView`. Never pass sibling data here.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from pydantic import BaseModel

from sutra.core.documents import AcceptanceCriterion, Contract, IdentityStatement, IntakeQuestions, Policy
from sutra.core.domain import BudgetBundle, UnitBudget


def doc(model: BaseModel | None, empty: str = "(none)") -> str:
    """Compact, stable JSON for any document."""
    if model is None:
        return empty
    return json.dumps(model.model_dump(mode="json", exclude_defaults=False), indent=1, ensure_ascii=False)


def budget(b: BudgetBundle) -> str:
    minutes = b.seconds // 60
    return f"${b.cost_usd:.2f}, {b.turns} turns, {minutes} min"


def unit_budget(b: UnitBudget) -> str:
    return f"{budget(b.remaining)} left" + (f", of which {budget(b.available)} can go to its units"
                                            if b.reserve + b.own != BudgetBundle.zero() else "")


# Real s5 run: "ask the human first" read as "wait until someone approves"; the leaf never ran the command, so the
# permission prompt that asks the human never fired.
OUTBOUND_RULE = ("To do an outbound or irreversible action, just run the command. Sutra pauses it and asks the human "
                 "for you; if they allow it, it runs; if they deny it, you get the denial. Never wait for, or ask for, "
                 "approval yourself, and never report blocked or waiting on approval.")


def policy(p: Policy) -> str:
    lines = [f"Layer: {p.kind.value}"]
    if p.scope:
        lines.append(f"Scope: {p.scope}")
    lines += [f"- Rule: {r}" for r in p.rules]
    lines += [f"- Forbidden: {f}" for f in p.forbidden]
    lines.append("- Connectors allowed: " + (", ".join(p.allowed_connectors) or "none"))
    lines.append("- Outbound or irreversible actions: " + (
        "the human approves each one when you run it (just run it: Sutra asks them for you)"
        if p.outbound_requires_approval else "allowed"))
    return "\n".join(lines)


def policy_chain(chain: Iterable[Policy]) -> str:
    return "\n\n".join(policy(p) for p in chain) or "(none)"


def identity(i: IdentityStatement | None) -> str:
    if i is None:
        return "(not formed yet)"
    t = i.tascoi
    return (
        f"{i.statement}\n"
        f"T: {t.transformation}\nA: {', '.join(t.actors)}\nS: {', '.join(t.suppliers)}\n"
        f"C: {', '.join(t.customers)}\nO: {', '.join(t.owners)}\nI: {', '.join(t.interveners)}"
    )


def criterion(a: AcceptanceCriterion) -> str:
    return a.description + (f" (check: {a.check})" if a.check else " (judged)")


def contract(c: Contract | None) -> str:
    """No budget here: how a job is judged or split must not depend on it; the turns that need it get their own line."""
    if c is None:
        return "(no contract yet)"
    lines = [f"Goal: {c.goal}", *([f"Who uses the result: {c.reader}"] if c.reader else []), "Acceptance criteria:"]
    lines += [f"- [{a.id}] {criterion(a)}" for a in c.acceptance]
    if c.inputs:
        lines.append("Files the user attached for this work (read them; paths relative to the workspace): "
                     + ", ".join(c.inputs))
    if c.notes:
        lines.append(f"Notes: {c.notes}")
    return "\n".join(lines)


def qa(questions: IntakeQuestions | None, answers: list[str]) -> str:
    qs = questions.questions if questions else []
    if not qs and not answers:
        return "(no questions were needed)"
    out = []
    for i, q in enumerate(qs):
        a = answers[i].strip() if i < len(answers) else ""
        if not a:  # skipped ("Skip, use defaults", or one left blank): the question's default stands
            a = f"(skipped: use the default: {q.default})" if q.default else "(skipped: no default; assume sensibly)"
        out.append(f"Q: {q.question}\nA: {a}")
    for a in answers[len(qs):]:
        out.append(f"A: {a}")
    return "\n\n".join(out)


def first_sentence(text: str, words: int = 20) -> str:
    """A short line for people when a model left the short field empty (old data, or a slip)."""
    import re
    text = " ".join(text.split())
    m = re.match(r"(.+?[.!?])(?:\s|$)", text)
    line = m.group(1) if m else text
    parts = line.split()
    return line if len(parts) <= words else " ".join(parts[:words]).rstrip(",;:") + "…"


def user_structure(us, bound: bool = True) -> str:
    """The structure the user stated (UserStructure), for S3's first structure."""
    if us is None or not us.stated:
        return "(the user didn't say: decide it yourself)"
    if not bound:
        return "(the user asked Sutra to decide the structure this time: decide it yourself)"
    lines = [f'The user said: "{us.quote}"' if us.quote else "The user said how to divide the work."]
    if not us.split:
        lines.append("- One unit: the root does the work itself (split false).")
    else:
        n = len(us.units) or us.count
        if n:
            lines.append(f"- Exactly {n} operational units at the top level.")
        for u in us.units:
            lines.append(f"- {u.title}" + (f": {u.goal}" if u.goal else ""))
    for parent, kids in us.sub_splits.items():
        lines.append(f"- {parent} must itself split into: " + "; ".join(
            k.title + (f" ({k.goal})" if k.goal else "") for k in kids))
    return "\n".join(lines)
