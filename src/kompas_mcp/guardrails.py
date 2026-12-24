"""Workstation guardrails: workspace sandbox, tool profiles, call budget, and loop detection."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ProfileName = Literal["cad", "eskd", "electrical", "full"]

ESCAPE_HATCH_TOOLS = {
    "api_invoke",
    "api_batch",
    "api_cast",
    "api_describe",
    "api_describe_interface",
    "api_catalog",
}

CAD_PROFILE_TOOLS = {
    "connect",
    "attach_active_model",
    "create_part",
    "open_model",
    "create_sketch",
    "extrude",
    "revolve",
    "inspect_model",
    "save_model",
    "export_model",
    "model_preview",
    "render_views",
    "blueprint_view",
    "import_dxf_to_sketch",
    "create_sheet_body",
    "unfold_to_dxf",
    "place_components",
    "add_mate",
    "insert_fastener",
    "check_collisions",
    "audit_assembly_links",
    "workstation_status",
    "list_documents",
    "close_document",
}

ESKD_PROFILE_TOOLS = CAD_PROFILE_TOOLS | {
    "configure_drawing_sheet",
    "create_associative_view",
    "create_section_view",
    "draw_position_leader",
    "draw_table",
    "draw_technical_requirements",
    "build_specification",
    "inspect_specification",
    "audit_drawing_layout",
    "export_drawing",
    "inspect_drawing",
}

ELECTRICAL_PROFILE_TOOLS = {
    "connect",
    "list_documents",
    "create_document",
    "open_document",
    "save_document",
    "close_document",
    "blueprint_view",
    "workstation_status",
    "export_drawing",
    "audit_drawing_layout",
}


class WorkspaceBoundaryError(PermissionError):
    """Raised when an agent attempts to access or write outside allowed workspace roots."""


class GuardrailTripError(RuntimeError):
    """Raised when session call budget or anti-loop protection trips."""


class WorkstationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ProfileName = "full"
    workspace_roots: list[str] = Field(default_factory=list)
    disable_escape_hatch: bool = False
    allow_overwrite: bool = True
    max_calls_per_session: int | None = Field(default=None, ge=1)
    max_consecutive_same_errors: int = Field(default=3, ge=1)
    max_consecutive_identical_calls: int = Field(default=3, ge=1)
    max_preview_px: int = Field(default=1280, ge=256, le=2400)

    @classmethod
    def load(cls, policy_path: str | Path | None = None) -> WorkstationPolicy:
        data: dict[str, Any] = {}
        env_policy = os.getenv("KOMPAS_MCP_POLICY")
        chosen = (
            Path(policy_path or env_policy).expanduser() if (policy_path or env_policy) else None
        )
        if chosen is not None:
            if not chosen.is_file():
                raise FileNotFoundError(f"Workstation policy file not found: {chosen}")
            data = json.loads(chosen.read_text(encoding="utf-8-sig"))

        # Environment overrides (handy for OpenClaw env blocks)
        if os.getenv("KOMPAS_MCP_PROFILE"):
            data["profile"] = os.getenv("KOMPAS_MCP_PROFILE")
        if os.getenv("KOMPAS_MCP_WORKSPACE_ROOT"):
            roots = [
                r.strip()
                for r in os.getenv("KOMPAS_MCP_WORKSPACE_ROOT", "").split(os.pathsep)
                if r.strip()
            ]
            if roots:
                data["workspace_roots"] = roots
        if os.getenv("KOMPAS_MCP_DISABLE_ESCAPE_HATCH") in {"1", "true", "TRUE", "yes"}:
            data["disable_escape_hatch"] = True
        if os.getenv("KOMPAS_MCP_MAX_CALLS"):
            data["max_calls_per_session"] = int(os.getenv("KOMPAS_MCP_MAX_CALLS", "0"))
        if os.getenv("KOMPAS_MCP_MAX_PREVIEW_PX"):
            data["max_preview_px"] = int(os.getenv("KOMPAS_MCP_MAX_PREVIEW_PX", "1280"))

        return cls.model_validate(data)

    def tool_allowed(self, tool_name: str) -> bool:
        if self.disable_escape_hatch and tool_name in ESCAPE_HATCH_TOOLS:
            return False
        if self.profile == "full":
            return True
        if self.profile == "cad":
            return tool_name in CAD_PROFILE_TOOLS
        if self.profile == "eskd":
            return tool_name in ESKD_PROFILE_TOOLS
        if self.profile == "electrical":
            return tool_name in ELECTRICAL_PROFILE_TOOLS or tool_name.startswith(
                ("create_e3", "build_pe3", "draw_e3", "inspect_e3", "electrical_")
            )
        return True

    def check_path(self, path_value: str | Path | None, *, label: str = "path") -> Path | None:
        if path_value is None:
            return None
        resolved = Path(path_value).expanduser().resolve()
        if not self.workspace_roots:
            return resolved
        allowed = [Path(r).expanduser().resolve() for r in self.workspace_roots]
        for root in allowed:
            if resolved == root or resolved.is_relative_to(root):
                return resolved
        raise WorkspaceBoundaryError(
            f"Access denied for {label} '{resolved}': outside allowed workspace_roots "
            f"{[str(r) for r in allowed]}."
        )


class SessionGuard:
    """Tracks per-session tool budget and detects stuck error/retry loops."""

    def __init__(self, policy: WorkstationPolicy | None = None):
        self.policy = policy or WorkstationPolicy()
        self.total_calls = 0
        self._last_call_sig: str | None = None
        self._same_call_streak = 0
        self._last_err_sig: str | None = None
        self._same_err_streak = 0

    def reset(self, policy: WorkstationPolicy | None = None):
        if policy is not None:
            self.policy = policy
        self.total_calls = 0
        self._last_call_sig = None
        self._same_call_streak = 0
        self._last_err_sig = None
        self._same_err_streak = 0

    @staticmethod
    def _sig(tool_name: str, payload: Any) -> str:
        raw = json.dumps({"tool": tool_name, "payload": payload}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def before_call(self, tool_name: str, args_summary: dict[str, Any] | None = None):
        if not self.policy.tool_allowed(tool_name):
            raise WorkspaceBoundaryError(
                f"Tool '{tool_name}' is disabled by workstation policy (profile={self.policy.profile})."
            )
        if (
            self.policy.max_calls_per_session is not None
            and self.total_calls >= self.policy.max_calls_per_session
        ):
            raise GuardrailTripError(
                f"Session tool call budget reached ({self.policy.max_calls_per_session} calls). "
                "Stop and ask the user whether to continue in a new session."
            )
        sig = self._sig(tool_name, args_summary or {})
        if sig == self._last_call_sig:
            self._same_call_streak += 1
        else:
            self._last_call_sig = sig
            self._same_call_streak = 1
        if self._same_call_streak > self.policy.max_consecutive_identical_calls:
            raise GuardrailTripError(
                f"Loop guard tripped: '{tool_name}' called identically "
                f"{self._same_call_streak} times in a row. Stop and report to the user."
            )
        self.total_calls += 1

    def record_success(self):
        self._last_err_sig = None
        self._same_err_streak = 0

    def record_error(self, tool_name: str, error: Exception):
        sig = self._sig(tool_name, f"{type(error).__name__}:{str(error)[:200]}")
        if sig == self._last_err_sig:
            self._same_err_streak += 1
        else:
            self._last_err_sig = sig
            self._same_err_streak = 1
        if self._same_err_streak >= self.policy.max_consecutive_same_errors:
            raise GuardrailTripError(
                f"Error loop guard tripped: '{tool_name}' failed {self._same_err_streak} times "
                f"with the same error ({type(error).__name__}: {error}). "
                "Stop retrying and ask the user for guidance."
            ) from error

    def status(self) -> dict[str, Any]:
        remaining = (
            None
            if self.policy.max_calls_per_session is None
            else max(0, self.policy.max_calls_per_session - self.total_calls)
        )
        return {
            "profile": self.policy.profile,
            "workspace_roots": self.policy.workspace_roots,
            "disable_escape_hatch": self.policy.disable_escape_hatch,
            "allow_overwrite": self.policy.allow_overwrite,
            "max_preview_px": self.policy.max_preview_px,
            "calls_used": self.total_calls,
            "calls_remaining": remaining,
            "max_calls_per_session": self.policy.max_calls_per_session,
        }


def apply_policy_to_mcp(mcp, policy: WorkstationPolicy) -> list[str]:
    """Remove tools not allowed by `policy` from the FastMCP tool registry before serving."""
    removed: list[str] = []
    tool_manager = getattr(mcp, "_tool_manager", None)
    tools_dict = getattr(tool_manager, "_tools", None)
    if not isinstance(tools_dict, dict):
        return removed
    for name in list(tools_dict.keys()):
        if not policy.tool_allowed(name):
            tools_dict.pop(name, None)
            removed.append(name)
    return sorted(removed)
