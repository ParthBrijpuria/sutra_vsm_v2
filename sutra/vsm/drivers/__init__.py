"""Role drivers (`sutra.core.protocols.RoleDriver`). The engine wires `default_drivers()`."""

from sutra.vsm.drivers.audit import AuditDriver
from sutra.vsm.drivers.base import BaseDriver, DriverError
from sutra.vsm.drivers.budget import BudgetRequestDriver
from sutra.vsm.drivers.control import ConflictDecisionDriver, IntegrationDriver, ReworkDriver
from sutra.vsm.drivers.hold import HoldDriver
from sutra.vsm.drivers.followups import ChangeDriver, FailureDriver, FollowUpDriver
from sutra.vsm.drivers.intake import S3IntakeDriver, S4IntakeDriver, S5Driver, StructureDriver
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.limits import LimitDriver
from sutra.vsm.drivers.report_driver import ReportDriver
from sutra.vsm.drivers.review import ContractReviewDriver
from sutra.vsm.drivers.s2 import S2Driver
from sutra.vsm.drivers.s2_code import S2CoordinationDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver
from sutra.vsm.drivers.stall import HoldReleaseDriver, LeafWatchDriver


def default_drivers(**kw) -> list[BaseDriver]:
    """Every VSM driver, one instance each. Keyword arguments (now, prompts_dir) go to each driver."""
    return [S5Driver(**kw), S4IntakeDriver(**kw), S3IntakeDriver(**kw), StructureDriver(**kw), SplitJudgeDriver(**kw), S2Driver(**kw),
            S2CoordinationDriver(**kw), LeafDriver(**kw), LeafWatchDriver(**kw), HoldReleaseDriver(**kw), AuditDriver(**kw), IntegrationDriver(**kw),
            ReworkDriver(**kw), ContractReviewDriver(**kw), HoldDriver(**kw), ConflictDecisionDriver(**kw), FollowUpDriver(**kw), ChangeDriver(**kw),
            FailureDriver(**kw), ReportDriver(**kw), BudgetRequestDriver(**kw), LimitDriver(**kw)]


__all__ = ["BaseDriver", "DriverError", "default_drivers", "BudgetRequestDriver", "S5Driver", "S4IntakeDriver", "S3IntakeDriver", "StructureDriver",
           "SplitJudgeDriver", "S2Driver", "S2CoordinationDriver", "LeafDriver", "LeafWatchDriver", "HoldReleaseDriver", "AuditDriver",
           "IntegrationDriver", "ReworkDriver", "ContractReviewDriver", "HoldDriver", "ConflictDecisionDriver", "FollowUpDriver", "ChangeDriver",
           "FailureDriver", "ReportDriver", "LimitDriver"]
