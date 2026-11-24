"""Admin API for registrations. Every route requires the admin claim."""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.auth import AdminUser, require_admin
from app.config import Settings, get_settings
from app.domain.status import Actor, RegistrationStatus, TransitionError
from app.drive.organizer import FilesOrganizer, OrganizeError
from app.firebase import get_db
from app.reports.excel import XLSX_MIME, master_report
from app.reports.sheet_log import RegistrationSheetLog, sync_sheet_in_background
from app.storage.base import Store
from app.storage.firestore_store import FirestoreStore
from app.validation.deps import get_organizer, get_pipeline, get_sheet_log
from app.validation.pipeline import PipelineError, ValidationPipeline
from app.whatsapp.client import WhatsAppSender, make_client

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["registrations"])


def get_store() -> Store:
    return FirestoreStore(get_db())


def get_admin_sender(settings: Settings = Depends(get_settings)) -> WhatsAppSender:
    return make_client(settings)


def _actor(admin: AdminUser) -> Actor:
    return Actor("admin", admin.uid)


def _customer_or_404(store: Store, ref: str) -> dict[str, Any]:
    customer = store.get_customer(ref)
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No registration {ref}")
    return customer


def _summary(c: dict[str, Any]) -> dict[str, Any]:
    ai = c.get("ai_validation") or {}
    return {
        "reference": c.get("reference"),
        "display_name": c.get("display_name"),
        "customer_type": c.get("customer_type"),
        "registration_status": c.get("registration_status"),
        "ai_outcome": ai.get("outcome"),
        "ai_approved": bool(ai.get("approved_by")),
        "payment_confirmed": c.get("payment_confirmed", False),
        "phone": c.get("phone"),
        "created_at": c.get("created_at"),
    }


# ---------- reading ----------


@router.get("/registrations")
def list_registrations(
    status_filter: RegistrationStatus | None = Query(None, alias="status"),
    limit: int = Query(200, ge=1, le=500),
    _: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
) -> list[dict[str, Any]]:
    return [_summary(c) for c in store.list_customers(status_filter.value if status_filter else None, limit)]


@router.get("/registrations/{customer_ref}")
def get_registration(
    customer_ref: str,
    _: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    customer = _customer_or_404(store, customer_ref)
    report = store.get_latest_validation_report(customer_ref)
    return {
        "customer": customer,
        "documents": store.list_documents(customer_ref),
        "validation": {k: report.get(k) for k in ("outcome", "checks", "errors", "created_at")} if report else None,
        "status_history": store.get_status_history(customer_ref),
    }


@router.get("/notifications")
def list_notifications(
    _: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
) -> list[dict[str, Any]]:
    return store.list_admin_notifications()


@router.get("/reports/master.xlsx")
def download_master_report(
    _: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
) -> Response:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return Response(
        content=master_report(store.list_customers(limit=500)),
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="TIN_master_report_{stamp}.xlsx"'},
    )


# ---------- actions ----------


@router.post("/registrations/{customer_ref}/validate")
async def validate_registration(
    customer_ref: str,
    background_tasks: BackgroundTasks,
    admin: AdminUser = Depends(require_admin),
    pipeline: ValidationPipeline | None = Depends(get_pipeline),
    sheet_log: RegistrationSheetLog | None = Depends(get_sheet_log),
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
    background_tasks.add_task(sync_sheet_in_background, sheet_log, customer_ref)
    return {
        "customer_ref": report.customer_ref,
        "outcome": report.outcome,
        "requested_by": admin.uid,
        "checks": [c.model_dump(mode="json") for c in report.checks],
        "errors": report.errors,
    }


class NoteBody(BaseModel):
    note: str = Field("", max_length=1000)


@router.post("/registrations/{customer_ref}/approve-validation")
async def approve_validation(
    customer_ref: str,
    body: NoteBody,
    background_tasks: BackgroundTasks,
    admin: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
    organizer: FilesOrganizer | None = Depends(get_organizer),
    sheet_log: RegistrationSheetLog | None = Depends(get_sheet_log),
) -> dict[str, Any]:
    """Accept an AI result that needed review, then file the registration in Drive."""
    customer = _customer_or_404(store, customer_ref)
    ai = customer.get("ai_validation") or {}
    if customer["registration_status"] != RegistrationStatus.AI_VALIDATION.value or ai.get("outcome") != "NEEDS_REVIEW":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only registrations waiting for AI review can be approved")
    if not body.note.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Write a short note on what you checked")

    store.approve_validation(customer_ref, _actor(admin), body.note.strip())
    filed = await _organize(organizer, customer_ref) if organizer else None
    background_tasks.add_task(sync_sheet_in_background, sheet_log, customer_ref)
    return {"approved": True, "drive": filed}


@router.post("/registrations/{customer_ref}/organize")
async def organize_registration(
    customer_ref: str,
    background_tasks: BackgroundTasks,
    _: AdminUser = Depends(require_admin),
    organizer: FilesOrganizer | None = Depends(get_organizer),
    sheet_log: RegistrationSheetLog | None = Depends(get_sheet_log),
) -> dict[str, Any]:
    """File (or retry filing) a cleared registration in Google Drive."""
    if organizer is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Google Drive filing is not configured (GOOGLE_DRIVE_ENABLED and WHATSAPP_ACCESS_TOKEN)",
        )
    filed = await _organize(organizer, customer_ref)
    background_tasks.add_task(sync_sheet_in_background, sheet_log, customer_ref)
    return {"drive": filed}


async def _organize(organizer: FilesOrganizer, customer_ref: str) -> dict[str, Any]:
    try:
        return await organizer.organize(customer_ref)
    except OrganizeError as err:
        raise HTTPException(status.HTTP_409_CONFLICT, str(err))


class PaymentBody(BaseModel):
    payment_reference: str = Field(..., min_length=3, max_length=100, description="Bank slip or transfer reference")
    amount_lkr: float | None = Field(None, gt=0)
    note: str = Field("", max_length=1000)


@router.post("/registrations/{customer_ref}/confirm-payment")
async def confirm_payment(
    customer_ref: str,
    body: PaymentBody,
    background_tasks: BackgroundTasks,
    admin: AdminUser = Depends(require_admin),
    store: Store = Depends(get_store),
    sender: WhatsAppSender = Depends(get_admin_sender),
    sheet_log: RegistrationSheetLog | None = Depends(get_sheet_log),
) -> dict[str, Any]:
    """Manual payment confirmation: the only way a registration reaches PAYMENT_CONFIRMED.

    The admin checks the payment outside this system first. The admin's id,
    the time and the slip reference are recorded. This is what will start
    Automation 2 (IRD preparation) once it is built.
    """
    customer = _customer_or_404(store, customer_ref)
    if customer["registration_status"] != RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION.value:
        raise HTTPException(status.HTTP_409_CONFLICT, "This registration is not waiting for payment confirmation")

    details = {
        "payment_reference": body.payment_reference.strip(),
        "amount_lkr": body.amount_lkr,
        "note": body.note.strip(),
    }
    try:
        store.update_status(
            customer_ref, RegistrationStatus.PAYMENT_CONFIRMED, _actor(admin),
            note=f"Payment {details['payment_reference']}",
        )
    except TransitionError as err:
        raise HTTPException(status.HTTP_409_CONFLICT, str(err))
    store.record_payment(customer_ref, _actor(admin), details)
    background_tasks.add_task(sync_sheet_in_background, sheet_log, customer_ref)
    store.add_admin_notification(
        customer_ref, "READY_FOR_IRD", f"{customer_ref}: payment confirmed. Ready for IRD preparation."
    )
    # Automation 2 (Playwright IRD workflow) is not built yet; it will start from here.
    try:
        await sender.send_text(
            customer["whatsapp_id"],
            f"Thank you. We have confirmed your payment for {customer_ref}. "
            "We will now prepare your IRD application.",
        )
    except Exception:
        log.exception("Could not send payment confirmation for %s", customer_ref)
    return {"customer_ref": customer_ref, "registration_status": RegistrationStatus.PAYMENT_CONFIRMED.value,
            "confirmed_by": admin.uid}
