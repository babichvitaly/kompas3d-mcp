"""One SDK facade for default diagnostics, explicit copying and model-SP authoring."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .workflow_archive import preflight_archive, stage_archive


class WorkflowLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    files: int = Field(default=10000, ge=1, le=50000)
    placements: int = Field(default=20000, ge=1, le=100000)
    edges: int = Field(default=30000, ge=1, le=100000)
    expanded_edges: int = Field(default=60000, ge=1, le=500000)
    file_bytes: int = Field(default=256 * 1024 * 1024, ge=1, le=1024**3)
    total_bytes: int = Field(default=2 * 1024**3, ge=1, le=16 * 1024**3)
    source_text_bytes: int = Field(default=16 * 1024 * 1024, ge=1, le=64 * 1024 * 1024)
    rows: int = Field(default=1000, ge=1, le=5000)
    nodes: int = Field(default=10000, ge=1, le=50000)
    depth: int = Field(default=32, ge=1, le=64)


class ReferenceOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    parent: str
    stored: str
    target: str
    parent_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    target_sha256: str = Field(pattern="^[a-f0-9]{64}$")


class ProjectSpecificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["diagnose", "stage", "apply", "inspect_pending", "discard_pending"] = "diagnose"
    archive: str | None = None
    archive_sha256: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    entrypoint: str | None = None
    additional_roots: list[str] = Field(default_factory=list, max_length=50)
    manifest_member: str = "MANIFEST_SHA256.json"
    prefix: str = "payload"
    destination: str | None = None
    reference_overrides: list[ReferenceOverride] = Field(default_factory=list, max_length=30000)
    stage_root: str | None = None
    exclusive_access_confirmed: bool = False
    protected_roots: list[str] = Field(default_factory=list, max_length=50)
    target_uuids: list[str] = Field(default_factory=list, max_length=100)
    property_ids: list[int] = Field(default_factory=lambda: [4, 5], min_length=1, max_length=2)
    diagnosis_digest: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    recovery_token: str | None = None
    expected_rows: int | None = Field(default=None, ge=0, le=5000)
    expected_nodes: int | None = Field(default=None, ge=1, le=50000)
    limits: WorkflowLimits = Field(default_factory=WorkflowLimits)

    @model_validator(mode="after")
    def explicit_scope(self):
        if len(set(self.property_ids)) != len(self.property_ids) or not set(self.property_ids) <= {
            4,
            5,
        }:
            raise ValueError("Only distinct designation/name properties4/5")
        if len(set(self.target_uuids)) != len(self.target_uuids):
            raise ValueError("Explicit unique target UUIDs required")
        if self.action in {"inspect_pending", "discard_pending"}:
            if not self.recovery_token or not self.exclusive_access_confirmed:
                raise ValueError("Explicit retained-run token and coordinated session required")
        elif self.stage_root:
            if self.archive or self.destination:
                raise ValueError("Choose an archive preflight or an existing SDK stage, not both")
            if self.action == "stage" or not self.exclusive_access_confirmed:
                raise ValueError("Native stage inspection requires coordinated exclusive access")
        elif not (self.archive and self.archive_sha256 and self.entrypoint):
            raise ValueError("Pinned archive/assembly entrypoint or SDK stage required")
        if self.action == "stage" and not self.destination:
            raise ValueError("Explicit new destination required")
        if self.action == "apply" and not (
            self.stage_root and self.diagnosis_digest and self.target_uuids
        ):
            raise ValueError(
                "Apply requires reviewed diagnosis digest and exact target UUIDs in an SDK stage"
            )
        return self


def needs_native(request):
    return bool(request.stage_root or request.action in {"inspect_pending", "discard_pending"})


def execute(request, k=None):
    """Default archive preflight is offline and creates no output, including no stage.

    Native modes run only on the caller's coordinated STA worker. No app launch,
    overwrite, implicit property reset or automatic failure recovery is allowed.
    """
    request = ProjectSpecificationRequest.model_validate(request)
    if needs_native(request):
        if k is None:
            raise ValueError("Native workflow requires the existing STA backend")
        from .workflow_native import execute_native

        return execute_native(k, request)
    if request.action == "stage":
        return stage_archive(request)
    return preflight_archive(request)
