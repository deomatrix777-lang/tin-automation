"""Admin API for registrations."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import AdminUser, require_admin
from app.validation.deps import get_pipeline
from app.validation.pipeline import PipelineError, ValidationPipeline

router = APIRouter(prefix="/api/registrations", tags=["registrations"])


@router.post("/{customer_ref}/validate")
async def validate_registration(
    customer_ref: str,
    admin: AdminUser = Depends(require_admin),
    pipeline: ValidationPipeline | None = Depends(get_pipeline),
) -> dict[str, Any]:
    """Run (or re-run) AI validation for one registration and return the result."""
    if pipeline is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AI validation is not configured (needs ANTHROPIC_API_KEY and WHATSAPP_ACCESS_TOKEN)",
        )
    try:
        report = await pipeline.run(customer_ref)
    except PipelineError as err:
        raise HTTPException(status.HTTP_409_CONFLICT, str(err))
    return {
        "customer_ref": report.customer_ref,
        "outcome": report.outcome,
        "requested_by": admin.uid,
        "checks": [c.model_dump(mode="json") for c in report.checks],
        "errors": report.errors,
    }
