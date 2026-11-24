"""What we ask for each registration type.

PROVISIONAL: these fields and documents are a working draft. They must be
checked against the IRD's current requirements for each registration type
before going live.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from app.conversation.models import RegistrationType
from app.domain import validators as v


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    prompt: str
    validate: Callable[[str], str | int]
    allow_same_phone: bool = False


@dataclass(frozen=True)
class Group:
    """A repeated set of fields, such as one entry per director."""

    key: str
    item_label: str  # "Director"
    count_prompt: str
    min_count: int
    fields: tuple[Field, ...]
    max_count: int = 20


@dataclass(frozen=True)
class Document:
    key: str
    label: str
    prompt: str
    per_group: str | None = None  # ask once per member of this group


@dataclass(frozen=True)
class Flow:
    type: RegistrationType
    label: str
    items: tuple[Field | Group, ...]
    documents: tuple[Document, ...]


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    prompt: str
    validate: Callable[[str], str | int]
    allow_same_phone: bool = False


@dataclass(frozen=True)
class DocumentStep:
    key: str
    label: str
    prompt: str


# ---------- Reusable fields ----------

FULL_NAME = Field("full_name", "Full name", "What is your full name, exactly as shown on your NIC?", v.validate_person_name)
NIC = Field("nic", "NIC number", "What is your NIC number? (old format like 851234567V, or the new 12-digit number)", v.validate_nic)
DOB = Field("dob", "Date of birth", "What is your date of birth? (DD/MM/YYYY)", v.validate_date)
HOME_ADDRESS = Field("address", "Residential address", "What is your residential address?", v.validate_address)
EMAIL = Field("email", "Email", "What is your email address?", v.validate_email)
PHONE = Field(
    "phone",
    "Contact number",
    "What is your contact phone number? Reply SAME to use this WhatsApp number.",
    v.validate_phone,
    allow_same_phone=True,
)
BUSINESS_REG_NO = Field(
    "business_reg_no",
    "Business registration number",
    "What is the business registration number on your business registration certificate?",
    v.validate_reference_text,
)
BUSINESS_ADDRESS = Field("business_address", "Business address", "What is the business address?", v.validate_address)

PERSON_NAME = Field("name", "Full name", "full name, exactly as shown on the NIC?", v.validate_person_name)
PERSON_NIC = Field("nic", "NIC number", "NIC number?", v.validate_nic)

NIC_FRONT = Document("nic_front", "NIC (front)", "Please send a clear photo of the FRONT of your NIC.")
NIC_BACK = Document("nic_back", "NIC (back)", "Please send a clear photo of the BACK of your NIC.")
BUSINESS_CERT = Document(
    "business_registration_certificate",
    "Business registration certificate",
    "Please send your business registration certificate (photo or PDF).",
)


FLOWS: dict[RegistrationType, Flow] = {
    RegistrationType.INDIVIDUAL: Flow(
        RegistrationType.INDIVIDUAL,
        "Individual",
        (FULL_NAME, NIC, DOB, HOME_ADDRESS, EMAIL, PHONE),
        (NIC_FRONT, NIC_BACK),
    ),
    RegistrationType.SOLE_PROPRIETORSHIP: Flow(
        RegistrationType.SOLE_PROPRIETORSHIP,
        "Sole Proprietorship",
        (
            FULL_NAME,
            NIC,
            DOB,
            HOME_ADDRESS,
            Field("business_name", "Business name", "What is the registered name of your business?", v.validate_organisation_name),
            BUSINESS_REG_NO,
            BUSINESS_ADDRESS,
            EMAIL,
            PHONE,
        ),
        (NIC_FRONT, NIC_BACK, BUSINESS_CERT),
    ),
    RegistrationType.PARTNERSHIP: Flow(
        RegistrationType.PARTNERSHIP,
        "Partnership",
        (
            Field("partnership_name", "Partnership name", "What is the registered name of the partnership?", v.validate_organisation_name),
            BUSINESS_REG_NO,
            BUSINESS_ADDRESS,
            Group("partners", "Partner", "How many partners are there? (reply with a number)", 2, (PERSON_NAME, PERSON_NIC)),
            EMAIL,
            PHONE,
        ),
        (
            BUSINESS_CERT,
            Document("partner_nic", "NIC", "Please send a photo or PDF of {who}'s NIC, showing both sides.", per_group="partners"),
        ),
    ),
    RegistrationType.PRIVATE_LIMITED_COMPANY: Flow(
        RegistrationType.PRIVATE_LIMITED_COMPANY,
        "Private Limited Company",
        (
            Field("company_name", "Company name", "What is the registered company name?", v.validate_organisation_name),
            Field(
                "company_reg_no",
                "Company registration number",
                "What is the company registration number? (starts with PV, for example PV 12345)",
                v.validate_company_reg,
            ),
            Field("registered_address", "Registered address", "What is the company's registered address?", v.validate_address),
            Group("directors", "Director", "How many directors does the company have? (reply with a number)", 1, (PERSON_NAME, PERSON_NIC)),
            EMAIL,
            PHONE,
        ),
        (
            Document(
                "certificate_of_incorporation",
                "Certificate of incorporation",
                "Please send the certificate of incorporation (photo or PDF).",
            ),
            Document("director_nic", "NIC", "Please send a photo or PDF of {who}'s NIC, showing both sides.", per_group="directors"),
        ),
    ),
}


def _who(group: Group, index: int, count: int) -> str:
    return f"{group.item_label} {index + 1}" if count > 1 else group.item_label.lower()


def field_steps(flow: Flow, answers: dict[str, str | int]) -> Iterator[Step]:
    """All question steps, in order. Group members appear once the count is known."""
    for item in flow.items:
        if isinstance(item, Field):
            yield Step(item.key, item.label, item.prompt, item.validate, item.allow_same_phone)
            continue

        count_key = f"{item.key}.count"
        minimum, maximum = item.min_count, item.max_count
        yield Step(
            count_key,
            f"Number of {item.item_label.lower()}s",
            item.count_prompt,
            lambda raw, lo=minimum, hi=maximum: v.validate_count(raw, lo, hi),
        )
        count = answers.get(count_key)
        if not isinstance(count, int):
            return  # members are unknown until the count is answered
        for i in range(count):
            for f in item.fields:
                yield Step(
                    f"{item.key}.{i}.{f.key}",
                    f"{item.item_label} {i + 1} {f.label.lower()}",
                    f"{item.item_label} {i + 1} of {count}: {f.prompt}",
                    f.validate,
                )


def document_steps(flow: Flow, answers: dict[str, str | int]) -> Iterator[DocumentStep]:
    groups = {i.key: i for i in flow.items if isinstance(i, Group)}
    for doc in flow.documents:
        if doc.per_group is None:
            yield DocumentStep(doc.key, doc.label, doc.prompt)
            continue
        group = groups[doc.per_group]
        count = int(answers.get(f"{group.key}.count", 0))
        for i in range(count):
            name = answers.get(f"{group.key}.{i}.name", f"{group.item_label} {i + 1}")
            who = f"{_who(group, i, count).capitalize()} ({name})"
            yield DocumentStep(
                f"{doc.key}.{i}",
                f"{group.item_label} {i + 1} {doc.label}",
                doc.prompt.format(who=who),
            )


def next_field_step(flow: Flow, answers: dict[str, str | int]) -> Step | None:
    return next((s for s in field_steps(flow, answers) if s.key not in answers), None)


def next_document_step(flow: Flow, answers: dict[str, str | int], received: dict) -> DocumentStep | None:
    return next((d for d in document_steps(flow, answers) if d.key not in received), None)
