"""Automation 2: prepare one IRD TIN application, then hand over to staff.

    PAYMENT_CONFIRMED (or FAILED / WAITING_FOR_HUMAN_REVIEW to prepare again)
      → IRD_AUTOMATION_RUNNING   browser opens; a person types the CAPTCHA
      → WAITING_FOR_HUMAN_REVIEW form filled and documents attached; staff check it,
                                 authorise in the dashboard, then press Save and
                                 Submit on the IRD site themselves
      → FAILED                   if anything goes wrong; nothing was submitted

The run report (what was filled, what is missing, what staff must do by hand)
and a screenshot go to Firestore and the customer's Drive folder.
"""

import json
import logging
import mimetypes
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.domain.status import Actor, RegistrationStatus
from app.ird.plan import FormPlan, build_plan
from app.ird.portal import FillResult, Portal, PortalError
from app.storage.base import Store

log = logging.getLogger(__name__)

STARTABLE = {
    RegistrationStatus.PAYMENT_CONFIRMED,
    RegistrationStatus.FAILED,
    RegistrationStatus.WAITING_FOR_HUMAN_REVIEW,
}
DRIVE_FOLDER = "06_IRD_PREPARATION"


class RunError(Exception):
    pass


class DocumentFiles(Protocol):
    async def fetch(self, document: dict[str, Any]) -> tuple[bytes, str]:
        """The file's bytes and MIME type."""
        ...


class ReportUploader(Protocol):
    def upload(self, name: str, data: bytes, mime_type: str, parent_id: str) -> str: ...


@dataclass
class RunReport:
    customer_ref: str
    registration_type: str
    started_at: str
    run_by: str
    finished_at: str = ""
    results: list[FillResult] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)
    outcome: str = "RUNNING"  # READY_FOR_REVIEW, FAILED, INSPECTED
    error: str = ""

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.results:
            out[r.status] = out.get(r.status, 0) + 1
        return out

    def needs_staff(self) -> list[FillResult]:
        return [r for r in self.results if r.status != "filled"]

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "counts": self.counts()}


def check_ready(customer: dict[str, Any] | None, ref: str) -> None:
    if customer is None:
        raise RunError(f"No registration {ref}")
    status = RegistrationStatus(customer["registration_status"])
    if status not in STARTABLE:
        raise RunError(f"{ref} is {status}. The IRD form is prepared only after payment is confirmed.")
    if not customer.get("payment_confirmed"):
        raise RunError(f"{ref}: payment has not been confirmed by an admin.")
    if not (customer.get("declaration") or {}).get("accepted_at"):
        raise RunError(
            f"{ref}: the customer has not accepted the declaration that lets us submit for them. "
            "Ask them to confirm it on WhatsApp first."
        )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _extension(mime: str) -> str:
    return {"image/jpeg": ".jpg", "application/pdf": ".pdf"}.get(mime) or mimetypes.guess_extension(mime) or ""


class IrdPreparation:
    def __init__(
        self,
        store: Store,
        files: DocumentFiles,
        open_portal: Callable[[], Awaitable[Portal]],
        actor: Actor,
        drive: ReportUploader | None = None,
        say: Callable[[str], None] = print,
    ):
        self.store = store
        self.files = files
        self.open_portal = open_portal
        self.actor = actor
        self.drive = drive
        self.say = say

    async def inspect(self, ref: str, registration_type: str | None = None) -> list[dict]:
        """Read-only: list the form's labels, inputs and dropdown options after
        a person passes the CAPTCHA. Fills nothing and changes no status."""
        customer = self.store.get_customer(ref)
        if registration_type is None:
            if customer is None:
                raise RunError(f"No registration {ref}")
            registration_type = build_plan(customer, []).registration_type
        portal = await self.open_portal()
        try:
            await portal.open_registration(registration_type)
            self.say("In the browser: type the CAPTCHA and click Next. Nothing will be filled in.")
            await portal.wait_for_form()
            return await portal.describe_form()
        finally:
            await portal.close()

    async def prepare(self, ref: str, keep_open: bool = True) -> RunReport:
        customer = self.store.get_customer(ref)
        check_ready(customer, ref)
        assert customer is not None
        documents = self.store.list_documents(ref)
        plan = build_plan(customer, documents)
        report = RunReport(ref, plan.registration_type, _now(), f"{self.actor.kind}:{self.actor.id}",
                           manual=list(plan.manual))

        with tempfile.TemporaryDirectory(prefix=f"{ref}-") as tmp:
            paths = await self._download(plan, documents, Path(tmp), report)
            self.store.update_status(ref, RegistrationStatus.IRD_AUTOMATION_RUNNING, self.actor,
                                     note="IRD form preparation started")
            portal: Portal | None = None
            try:
                portal = await self.open_portal()
                opened = await portal.open_registration(plan.registration_type)
                if opened.status != "filled":
                    raise PortalError(f"Could not choose registration type: {opened.detail}")
                self.say("In the browser: type the CAPTCHA and click Next. Then wait; do not type in the form.")
                await portal.wait_for_form()
                await self._fill(portal, plan, paths, report)
                shot = await portal.screenshot()
            except Exception as err:
                await self._fail(ref, report, err)
                if portal is not None:
                    await portal.close()
                raise RunError(f"IRD preparation failed: {err}") from err

            report.outcome, report.finished_at = "READY_FOR_REVIEW", _now()
            self._save(ref, report, shot)
            self.store.update_status(ref, RegistrationStatus.WAITING_FOR_HUMAN_REVIEW, self.actor,
                                     note=self._summary_line(report))
            self.store.add_admin_notification(
                ref, "IRD_READY_FOR_REVIEW", f"{ref}: IRD form is filled in and waiting for review. "
                f"{len(report.needs_staff())} field(s) and {len(report.manual)} step(s) need staff.",
            )
            self._print_handover(report)
            if keep_open:
                await portal.wait_until_closed()
            await portal.close()
        return report

    async def _download(self, plan: FormPlan, documents: list[dict], folder: Path, report: RunReport) -> dict[str, Path]:
        by_key = {d["doc_key"]: d for d in documents}
        paths: dict[str, Path] = {}
        for item in plan.uploads:
            try:
                data, mime = await self.files.fetch(by_key[item.doc_key])
            except Exception as err:
                report.results.append(FillResult(item.label, "Supporting Documents", "error",
                                                 detail=f"could not get the file: {err}"))
                continue
            path = folder / f"{plan.customer_ref}_{item.doc_key.replace('.', '_')}{_extension(mime)}"
            path.write_bytes(data)
            paths[item.doc_key] = path
        return paths

    async def _fill(self, portal: Portal, plan: FormPlan, paths: dict[str, Path], report: RunReport) -> None:
        await self._fill_steps(portal, plan, paths, report)

    @classmethod
    async def _fill_steps(cls, portal: Portal, plan: FormPlan, paths: dict[str, Path], report: RunReport) -> None:
        seen = set(await portal.page_messages())
        for item in plan.fills:
            report.results.append(await portal.fill(item))
            await cls._check_page(portal, item.label, seen, report)
        for item in plan.uploads:
            if item.doc_key in paths:
                report.results.append(await portal.upload(item, paths[item.doc_key]))
                await cls._check_page(portal, item.label, seen, report)

    @staticmethod
    async def _check_page(portal: Portal, after: str, seen: set[str], report: RunReport) -> None:
        """Record new messages from the page, and stop if the form is gone
        (for example the IRD showed an error page)."""
        for message in set(await portal.page_messages()) - seen:
            seen.add(message)
            report.results.append(FillResult(f"Message from the IRD page after {after}", None, "error",
                                             detail=message))
        if (instead := await portal.form_present()) is not None:
            raise PortalError(f"The IRD form closed after {after}. The page shows: {instead}")

    async def _fail(self, ref: str, report: RunReport, err: Exception) -> None:
        log.exception("IRD preparation for %s failed", ref)
        report.outcome, report.error, report.finished_at = "FAILED", str(err), _now()
        try:
            self.store.set_ird_info(ref, {"last_run": report.as_dict()})
            self.store.update_status(ref, RegistrationStatus.FAILED, self.actor, note=f"IRD preparation: {err}")
            self.store.add_admin_notification(ref, "IRD_FAILED", f"{ref}: IRD preparation failed: {err}")
        except Exception:
            log.exception("Could not record the failure for %s", ref)

    def _save(self, ref: str, report: RunReport, screenshot: bytes) -> None:
        info: dict[str, Any] = {"last_run": report.as_dict()}
        folder = ((self.store.get_customer(ref) or {}).get("drive") or {}).get("subfolders", {}).get(DRIVE_FOLDER)
        if self.drive and folder:
            stamp = report.started_at.replace(":", "").replace("-", "")[:15]
            try:
                info["screenshot_file_id"] = self.drive.upload(f"{ref}_ird_form_{stamp}.png", screenshot,
                                                               "image/png", folder)
                info["report_file_id"] = self.drive.upload(
                    f"{ref}_ird_run_{stamp}.json", json.dumps(report.as_dict(), indent=2, default=str).encode(),
                    "application/json", folder)
            except Exception:
                log.exception("Could not save the IRD run to Drive for %s", ref)
        self.store.set_ird_info(ref, info)

    @staticmethod
    def _summary_line(report: RunReport) -> str:
        c = report.counts()
        return f"Filled {c.get('filled', 0)}; staff to check {len(report.needs_staff())}; manual steps {len(report.manual)}"

    def _print_handover(self, report: RunReport) -> None:
        lines = ["", f"{report.customer_ref}: the form is ready for review. Nothing has been submitted.", ""]
        if todo := report.needs_staff():
            lines.append("Fill or check these yourself:")
            lines += [f"  - {r.label}{f' ({r.section})' if r.section else ''}: {r.status} {r.detail}".rstrip()
                      for r in todo]
        if report.manual:
            lines.append("Do these by hand:")
            lines += [f"  - {m}" for m in report.manual]
        lines += ["", "Then: check every screen, click Authorise submission in the dashboard, and only then",
                  "press Save and Submit on the IRD site yourself. Record the acknowledgement number in the",
                  "dashboard. Close the browser when you are done."]
        self.say("\n".join(lines))
