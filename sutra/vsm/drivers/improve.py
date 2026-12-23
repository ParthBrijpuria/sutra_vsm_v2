"""Improve before the audit: when a worker first submits, it gets a turn in its own session to check its work against
the user's words by running it, and to make the weakest parts better or take another approach. It gets another while it
still finds something to change, at most `Settings.improve_rounds` (a later one costs little: the session is warm).
Asking plain Sonnet for this raised the judge's score on nearly every prompt for a few cents,
while an auditor only finds what breaks the contract.

Not for rework, changes and notices (the worker then fixes one named thing), and not when little budget is left: the
audit and a possible rework must still be paid.
"""

from __future__ import annotations

import logging

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core.domain import Role, UnitKind
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.decisions import Improvement
from sutra.vsm.drivers.base import BaseDriver, DriverError
from sutra.vsm.situation import user_words
from sutra.vsm.structured import answer_of, schema_of

log = logging.getLogger("sutra.vsm")

IMPROVE = "improve"
MIN_LEFT = 0.3  # of the unit's budget, in its scarcest dimension


def improve_due(view: UnitView) -> bool:
    me = view.unit.id
    if view.unit.kind != UnitKind.LEAF or not view.settings.improve_rounds:
        return False
    started = False  # a change that came before the first turn is simply part of the job
    cut_off = {e.call_id for e in view.history if isinstance(e, ev.AgentCallFinished) and e.error.startswith("interrupted")}
    for e in view.history:
        match e:
            case ev.AuditCompleted() if e.result.unit_id == me:
                return False
            case ev.ReworkRouted(to_unit_id=uid) if uid == me:
                return False
            case ev.ChangeRouted() if e.route.to_existing_child == me and started:
                return False
            case ev.AgentCallStarted(role=Role.LEAF, purpose=p) if e.unit_id == me:
                if p == IMPROVE and e.call_id not in cut_off:
                    return False
                started = True
    return _affordable(view)


def _affordable(view: UnitView) -> bool:
    b = view.budget  # money and turns: a unit's own seconds are an estimate, never a cut-off
    had = (b.allocated - b.delegated).model_copy(update={"seconds": 0})
    return (had - b.spent).lowest_fraction_of(had) >= MIN_LEFT


async def improve_first(driver: BaseDriver, view: UnitView, runner: UnitRunner) -> tuple[UnitView, list]:
    """The unit as it is when its audit can start, and what its improve turns did, for the log."""
    settled = getattr(runner, "settled_view", None)
    if settled is None:  # a runner that can't show what a turn changed (tests)
        return view, []
    view, out = await settled(), []
    for _ in range(view.settings.improve_rounds if improve_due(view) else 0):
        try:
            result = await driver.act(runner, view, "improve", role=Role.LEAF, purpose=IMPROVE,
                                      schema=schema_of(Improvement), request=user_words(view))
            done = Improvement.model_validate(answer_of(result) or {})
        except (DriverError, ValidationError) as e:  # never a reason to hold back the audit
            log.warning("improve turn of %s: %s", view.unit.id, e)
            view = await settled()
            break
        view = await settled()
        out.append(ev.ProgressReported(**driver.base(view, view.unit.id), text="Checked its own work before the audit: "
                                       + (done.note.strip() or "nothing left to improve")))
        if not done.changed or not _affordable(view):
            break
    return view, out
