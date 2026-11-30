"""One explicit SDK/MCP workflow entrypoint; offline default never initializes COM."""

import asyncio

from .project_specification import ProjectSpecificationRequest, execute, needs_native


def register(mcp, worker):
    @mcp.tool()
    async def project_specification_workflow(request: ProjectSpecificationRequest) -> dict:
        """Diagnose by default, stage a NEW copy explicitly, apply reviewed UUID edits explicitly.

        Archive diagnostics: no CAD and no file writes. Stage diagnostics: two
        read-only native openings, full bounded census and source-value proofs;
        coordinate exclusive CAD access first. Stage copies only declared roots'
        dependency closure, retaining required exact-byte aliases. Apply requires
        an SDK stage, diagnosis digest and selected UUIDs; one model Save and two
        result reopenings. Original/source/printed SPW documents are not edited.
        Failure retains owned RAM: inspect_pending/discard_pending use the returned
        call-scoped recovery token. Never blindly repeat a failed native operation.
        """
        if needs_native(request):
            return await worker.call(
                lambda k: execute(request, k),
                name="project_specification_workflow",
                metadata={"action": request.action, "stage_root": request.stage_root},
            )
        return await asyncio.to_thread(execute, request)
