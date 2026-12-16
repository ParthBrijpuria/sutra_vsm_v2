"""The live harness itself (fake mode only): the cost cap aborts the project and fails the scenario."""

from __future__ import annotations

import pytest

from sutra.core.domain import ProjectStatus

from .live import Approver, CostCapExceeded, Scenario, step


def test_cost_cap_cancels_the_project(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRA_E2E_COST_CAP", "0.50")
    live = Scenario("harness-cap", "fake", tmp_path)
    try:
        srv = live.server(fake_script=[
            step("s5", "u-root", "intake questions", structured={"questions": []}, cost=0.75),
            step("s5", "u-root", "identity", structured={"tascoi": {"transformation": "x"}, "statement": "x"},
                 repeat=True),
        ])
        srv.start()
        p = live.create_project(srv, goal="Anything", budget={"cost_usd": 5, "turns": 50, "seconds": 600},
                                approver=Approver())
        assert p.cap == 0.50
        with pytest.raises(CostCapExceeded):
            p.wait_status(ProjectStatus.READY, timeout=30)
        p.wait_status(ProjectStatus.FAILED, timeout=10)  # the harness cancelled it
        assert p.state.is_cancelled()
    finally:
        live.close()
