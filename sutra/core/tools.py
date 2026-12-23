"""Sutra MCP tool contracts (Q34) and which role may call which tool (Q16).

The Runtime thread implements these tools in `sutra/mcp/`; each tool call becomes one
or more events. Tool inputs are validated against the models below. A session only
sees the tools listed for its role in ROLE_TOOLS.

Decisions that S3/S3*/S4/S5 make in a single turn are returned through `--json-schema`
(the documents in sutra.core.documents); tools are used for actions inside long turns
and for everything leaf units do.
"""

from __future__ import annotations

from pydantic import Field

from sutra.core.documents import ASKED, BoardDecision, Conflict, InterfaceSpec, Limit, ProposedChild, ResourceEstimate
from sutra.core.domain import BudgetBundle, Model, Role
from sutra.core.events import AlgedonicTrigger


class ReadContractIn(Model):
    pass


class CheckManifestIn(Model):
    """Read-only: validate output/deliverable.json in the project workspace (VSM Q16)."""


class ReportProgressIn(Model):
    text: str


class ProposeSplitIn(Model):
    reason: str
    driver: str = Field(description="The axis your job differs along: skill, context needed, audience, certainty, "
                        "place, time or another")
    order: str = Field(default="", description="One line: which children start at once, and which wait for what")
    limit: Limit | None = Field(default=None, description="What stops you from doing the whole job well: the reason to "
                                "split at all")
    settled: str = Field(default="", description="What several children share, decided now and exactly (names, formats, "
                         "choices). Empty when they share nothing")
    children: list[ProposedChild] = Field(min_length=2)
    interfaces: list[InterfaceSpec] = Field(default_factory=list, description="provider/consumers use child keys")
    own_work: ResourceEstimate | None = Field(default=None, json_schema_extra=ASKED, description="What you "
                                              "still have to do yourself from now on")
    keep_completed_work: str = ""
    kept: list[str] = Field(default_factory=list, description="Ids of your own criteria that no child serves: you meet "
                            "them yourself, with finished work or when the parts are joined")
    join: str = Field(default="", description="One line: how the parts become the whole, and how the whole is tested")


class SubmitDeliverableIn(Model):
    summary: str
    paths: list[str] = Field(default_factory=list)


class PublishInterfaceIn(Model):
    interface_id: str
    path: str


class PostToS2In(Model):
    topic: str
    text: str
    decision: BoardDecision | None = Field(default=None, description="Set to post a decision to the board")


class RaiseConflictIn(Model):
    description: str


class ResolveConflictIn(Model):
    conflict_id: str
    resolution: str
    needs_contract_change: bool = False


class RaiseSignalIn(Model):
    trigger: AlgedonicTrigger
    detail: str


class RequestApprovalIn(Model):
    title: str
    detail: str
    options: list[str] = Field(default_factory=list)


class PermissionPromptIn(Model):
    """Shape the Claude CLI sends to --permission-prompt-tool (docs/cli-facts.md).

    The tool must return a dict: {"behavior":"allow","updatedInput":{...}} or
    {"behavior":"deny","message":"..."}.
    """

    tool_name: str
    input: dict
    tool_use_id: str | None = None


class RequestBudgetIn(Model):
    done: str = Field(description="What is finished and holds up, in one or two sentences")
    left: str = Field(description="What is still to do, in one or two sentences")
    reason: str = Field(description="Why the job takes more than was estimated, in one or two sentences")
    if_refused: str = Field(description="What the deliverable would lack without it, in one sentence")
    estimate: ResourceEstimate = Field(description="Your whole job as you see it now, what you already used included. "
                                       "Sutra works out how much more you need")


class ReportLimitIn(Model):
    limit: Limit
    done: str = Field(description="What is finished and holds up, in one or two sentences")
    left: str = Field(description="What is still to do, in one or two sentences")
    tried: str = Field(default="", description="What you already tried against it")


TOOL_INPUTS: dict[str, type[Model]] = {
    "read_contract": ReadContractIn,
    "report_progress": ReportProgressIn,
    "check_manifest": CheckManifestIn,
    "propose_split": ProposeSplitIn,
    "request_budget": RequestBudgetIn,
    "report_limit": ReportLimitIn,
    "submit_deliverable": SubmitDeliverableIn,
    "publish_interface": PublishInterfaceIn,
    "post_to_s2": PostToS2In,
    "raise_conflict": RaiseConflictIn,
    "resolve_conflict": ResolveConflictIn,
    "raise_signal": RaiseSignalIn,
    "request_approval": RequestApprovalIn,
    "permission_prompt": PermissionPromptIn,
}

PERMISSION_TOOL = "permission_prompt"

ROLE_TOOLS: dict[Role, list[str]] = {
    Role.LEAF: [
        "read_contract", "report_progress", "report_limit", "propose_split", "request_budget", "check_manifest",
        "submit_deliverable", "publish_interface", "post_to_s2", "raise_conflict", "raise_signal",
    ],
    Role.S2: ["read_contract", "resolve_conflict", "raise_signal"],
    Role.S3: ["read_contract", "check_manifest", "raise_signal", "request_approval"],  # Sutra submits the integration itself
    Role.S3_STAR: ["read_contract", "raise_signal"],
    Role.S4: ["read_contract", "raise_signal"],
    Role.S5: ["read_contract", "raise_signal", "request_approval"],
}

# Built-in Claude Code tools per role (Q16). Leaf: the full working set, sandboxed to its workspace.
ROLE_BUILTIN_TOOLS: dict[Role, list[str] | str] = {
    # Explicit list, not the CLI default set: ~47k -> ~10k tokens per fresh session (docs/cli-facts.md).
    Role.LEAF: ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "PowerShell", "WebFetch", "WebSearch"],
    Role.S2: [],
    Role.S3: ["Read", "Glob", "Grep", "Write", "Edit"],  # Write/Edit for integrating children's work
    Role.S3_STAR: ["Read", "Glob", "Grep", "Bash", "PowerShell", "WebFetch"],  # runs checks
    Role.S4: ["Read", "Glob", "Grep", "WebSearch", "WebFetch"],
    Role.S5: ["Read", "Glob", "Grep"],
}


def mcp_tool_name(tool: str) -> str:
    """Name the CLI uses for a Sutra MCP tool."""
    return f"mcp__sutra__{tool}"


def connector_prefix(server_name: str) -> str:
    """Tool prefix of an MCP server as the CLI names it (docs/cli-facts.md)."""
    import re

    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", server_name)


__all__ = [
    "TOOL_INPUTS", "ROLE_TOOLS", "ROLE_BUILTIN_TOOLS", "PERMISSION_TOOL", "mcp_tool_name",
    "connector_prefix", "Conflict",
]
