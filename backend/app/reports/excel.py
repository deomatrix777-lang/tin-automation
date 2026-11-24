"""Excel files generated from Firestore data.

Firestore stays the source of truth. These workbooks are reports for staff
and for the customer's Drive folder; they are regenerated, never edited back.
"""

from datetime import datetime
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

FIELD_LABELS = {
    "full_name": "Full name",
    "title": "Title",
    "name_with_initials": "Name with initials",
    "nic": "NIC number",
    "dob": "Date of birth",
    "gender": "Gender",
    "country_of_birth": "Country of birth",
    "address": "Permanent address",
    "district": "District",
    "province": "Province",
    "ds_division": "Divisional secretariat",
    "gn_division": "Grama Niladhari division",
    "address_matches_nic": "Address same as on NIC",
    "residential_same": "Lives at permanent address",
    "residential_address": "Residential address",
    "business_name": "Business name",
    "partnership_name": "Partnership name",
    "company_name": "Company name",
    "business_reg_no": "Business registration no.",
    "company_reg_no": "Company registration no.",
    "incorporation_date": "Date of incorporation",
    "commencement_date": "Date business started",
    "principal_activity": "Main business activity",
    "business_address": "Business address",
    "registered_address": "Registered address",
    "address_changed": "Registered address changed",
    "boi_registered": "Registered with BOI",
    "boi_start": "BOI start date",
    "boi_end": "BOI end date",
    "primary_business": "Main business",
    "has_parent": "Has a parent company",
    "parent_location": "Parent company is",
    "parent_reference": "Parent company ROC/TIN",
    "email": "Email",
    "phone": "Contact number",
    "preferred_language": "Preferred language",
    "contact_mode": "Preferred contact",
    "purpose": "Purpose of registration",
    "declarant_name": "Declaration signed by",
    "declarant_designation": "Signer's position",
    "declarant_phone": "Signer's phone",
}
PEOPLE_GROUPS = {"directors": "Director", "partners": "Partner"}
INDIVIDUAL_TYPES = {"INDIVIDUAL"}


def _fmt(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, (dict, list)):
        return str(value)
    return value


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list[Any]], first: bool = False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([_fmt(v) for v in row])
    for i, col in enumerate(header, start=1):
        width = max([len(str(col))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r) and r[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 60)
    ws.freeze_panes = "A2"
    return ws


def _to_bytes(wb: Workbook) -> bytes:
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def customer_workbook(
    customer: dict[str, Any],
    documents: list[dict[str, Any]],
    validation: dict[str, Any] | None = None,
) -> bytes:
    """One workbook per registration: details, people, documents, AI checks."""
    details = customer.get("details", {})
    wb = Workbook()
    rows: list[list[Any]] = [
        ["Reference", customer.get("reference")],
        ["Registration type", customer.get("customer_type")],
        ["Status", customer.get("registration_status")],
        ["Created", customer.get("created_at")],
    ]
    rows += [[label, details[key]] for key, label in FIELD_LABELS.items() if key in details]
    _sheet(wb, "Customer", ["Field", "Value"], rows, first=True)

    people = [
        [role, i + 1, p.get("name"), p.get("nic")]
        for group, role in PEOPLE_GROUPS.items()
        for i, p in enumerate(details.get(group, []))
    ]
    if people:
        _sheet(wb, "People", ["Role", "No.", "Full name", "NIC number"], people)

    _sheet(
        wb,
        "Documents",
        ["Document", "File type", "Status", "Drive file id"],
        [[d.get("label"), d.get("mime_type"), d.get("status"), d.get("drive_file_id")] for d in documents],
    )

    if validation:
        _sheet(
            wb,
            "AI validation",
            ["Subject", "Field", "Expected", "Found", "Confidence", "Result", "Severity"],
            [
                [c.get("subject"), c.get("field"), c.get("expected"), c.get("found"),
                 c.get("confidence"), c.get("result"), c.get("severity")]
                for c in validation.get("checks", [])
            ],
        )
    return _to_bytes(wb)


def master_report(customers: list[dict[str, Any]]) -> bytes:
    """All registrations: one sheet for individuals, one for businesses."""
    wb = Workbook()
    individual, corporate = [], []
    for c in sorted(customers, key=lambda c: c.get("reference", "")):
        d = c.get("details", {})
        ai = (c.get("ai_validation") or {}).get("outcome")
        if c.get("customer_type") in INDIVIDUAL_TYPES:
            individual.append([c.get("reference"), d.get("full_name"), d.get("nic"), d.get("dob"),
                               d.get("email"), d.get("phone"), c.get("registration_status"), ai,
                               c.get("payment_confirmed"), c.get("created_at")])
        else:
            name = d.get("company_name") or d.get("partnership_name") or d.get("business_name")
            reg = d.get("company_reg_no") or d.get("business_reg_no")
            people = len(d.get("directors", d.get("partners", []))) or 1
            corporate.append([c.get("reference"), c.get("customer_type"), name, reg, people,
                              d.get("email"), d.get("phone"), c.get("registration_status"), ai,
                              c.get("payment_confirmed"), c.get("created_at")])
    _sheet(wb, "Individual",
           ["Reference", "Full name", "NIC", "Date of birth", "Email", "Phone", "Status", "AI check",
            "Payment confirmed", "Created"], individual, first=True)
    _sheet(wb, "Corporate",
           ["Reference", "Type", "Name", "Registration no.", "Directors/partners/owners", "Email", "Phone",
            "Status", "AI check", "Payment confirmed", "Created"], corporate)
    return _to_bytes(wb)
