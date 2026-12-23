"""Generate ui/src/contracts/ (JSON schema + TypeScript types) from sutra.core.

Run: uv run python scripts/gen_ui_types.py   (then it calls json2ts through npx in ui/)
Owned by the orchestrator. Re-run after every contract change.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel

from sutra.core import api
from sutra.core import documents as docs
from sutra.core.events import Event
from sutra.core.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ui" / "src" / "contracts"


class SutraContracts(BaseModel):
    """Root type that pulls every UI-facing contract into one schema."""

    event: Event
    stream_message: api.StreamMessage
    project_summary: api.ProjectSummary
    new_project_request: api.NewProjectRequest
    intake_answers_request: api.IntakeAnswersRequest
    design_decision_request: api.DesignDecisionRequest
    follow_up_request: api.FollowUpRequest
    reclassify_request: api.ReclassifyRequest
    edit_change_request: api.EditChangeRequest
    control_request: api.ControlRequest
    approval_decision_request: api.ApprovalDecisionRequest
    health_status: api.HealthStatus
    settings: Settings
    deliverable_manifest: docs.DeliverableManifest


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    schema = SutraContracts.model_json_schema(mode="serialization")
    (OUT / "schema.json").write_text(json.dumps(schema, indent=2), encoding="utf-8")
    npx = shutil.which("npx")
    subprocess.run(
        [npx, "json2ts", "-i", "src/contracts/schema.json", "-o", "src/contracts/types.ts",
         "--unreachableDefinitions", "--maxItems", "-1", "--additionalProperties", "false",
         "--bannerComment", "/* Generated from sutra.core by scripts/gen_ui_types.py. Do not edit. */"],
        cwd=ROOT / "ui", check=True,
    )
    print("wrote", OUT / "types.ts")


if __name__ == "__main__":
    main()
