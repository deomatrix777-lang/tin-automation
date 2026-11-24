"""A dress rehearsal on the live IRD form with made-up sample data.

After a person passes the CAPTCHA, the automation fills the form exactly as it
would for a customer and attaches one blank sample PDF, then reports what
worked. It never presses Next, Save or Submit, so nothing reaches the IRD
except the form's own list look-ups; closing the browser discards it all.
"""

from pathlib import Path
from typing import Any

from app.ird.plan import build_plan
from app.ird.portal import FillResult, PlaywrightPortal, PortalError
from app.ird.runner import IrdPreparation, RunReport

SAMPLE_COMMON = {
    "email": "rehearsal@example.com", "phone": "+94770000000", "preferred_language": "English",
    "contact_mode": "Email", "purpose": "Tax purpose", "district": "COLOMBO",
    "ds_division": "THIMBIRIGASYAYA", "gn_division": "KOLLUPITIYA",
}
SAMPLES: dict[str, dict[str, Any]] = {
    "INDIVIDUAL": {
        # No NIC numbers: the IRD checks them against its records, and a made-up one is refused.
        "full_name": "REHEARSAL SAMPLE PERSON", "title": "Mr", "name_with_initials": "R.S. PERSON",
        "dob": "1990-01-15", "gender": "Male", "country_of_birth": "Sri Lanka",
        "resident_status": "Resident", "citizenship": "Citizen", "dual_citizenship": "No",
        "civil_status": "Married", "spouse_name": "REHEARSAL SAMPLE SPOUSE",
        "profession": "Others", "profession_other": "REHEARSAL", "income_sources": "Business",
        "address": "1 Sample Road, Colombo 03", "residential_same": "Yes", **SAMPLE_COMMON,
    },
    "PRIVATE_LIMITED_COMPANY": {
        "company_name": "REHEARSAL SAMPLE (PRIVATE) LIMITED", "salutation": "THE MANAGING DIRECTOR",
        "company_reg_no": "PV000000", "incorporation_date": "2020-01-10", "commencement_date": "2020-02-01",
        "principal_activity": "471130 GROCERY", "registered_address": "1 Sample Road, Colombo 03",
        "boi_registered": "Yes", "boi_start": "2020-03-01", "boi_end": "2030-03-01", "has_parent": "No",
        **SAMPLE_COMMON,
    },
    "PARTNERSHIP": {
        "partnership_name": "REHEARSAL SAMPLE PARTNERS", "salutation": "THE MANAGING PARTNER",
        "business_reg_no": "W00000", "commencement_date": "2019-03-01", "principal_activity": "471130 GROCERY",
        "business_address": "1 Sample Road, Colombo 03", "boi_registered": "No", **SAMPLE_COMMON,
    },
}

# The smallest valid PDF: one blank page.
BLANK_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>"
             b"endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


def sample_customer(customer_type: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    customer = {"reference": "REHEARSAL", "customer_type": customer_type, "details": dict(SAMPLES[customer_type])}
    nic = "director_nic.0" if customer_type == "PRIVATE_LIMITED_COMPANY" else (
        "partner_nic.0" if customer_type == "PARTNERSHIP" else "nic_front")
    return customer, [{"doc_key": nic, "label": "Sample NIC"}]


async def rehearse(portal: PlaywrightPortal, customer_type: str, folder: Path) -> list[FillResult]:
    customer, documents = sample_customer(customer_type)
    plan = build_plan(customer, documents)
    opened = await portal.open_registration(plan.registration_type)
    if opened.status != "filled":
        return [opened]
    portal.say("In the browser: type the CAPTCHA and click Next. Then do NOT press anything else.")
    await portal.wait_for_form()
    report = RunReport("REHEARSAL", plan.registration_type, "", "rehearsal")
    sample = folder / "rehearsal_sample.pdf"
    sample.write_bytes(BLANK_PDF)
    try:
        await IrdPreparation._fill_steps(portal, plan, {u.doc_key: sample for u in plan.uploads}, report)
    except PortalError as err:
        report.results.append(FillResult("Rehearsal stopped", None, "error", detail=str(err)))
    finally:
        (folder / f"rehearsal_{customer_type.lower()}.png").write_bytes(await portal.screenshot())
    return report.results
