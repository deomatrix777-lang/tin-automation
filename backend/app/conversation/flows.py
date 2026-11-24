"""What we ask for each registration type.

PROVISIONAL: these fields and documents are a working draft. They must be
checked against the IRD's current requirements for each registration type
before going live.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from app.conversation.models import RegistrationType
from app.domain import ird_lists as ird
from app.domain import validators as v


Answers = dict[str, str | int]
Condition = Callable[[Answers], bool]


def answered(key: str, value: str) -> Condition:
    """Ask a question only when an earlier answer has this value."""
    return lambda answers: answers.get(key) == value


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    prompt: str
    validate: Callable[[str], str | int]
    allow_same_phone: bool = False
    when: Condition | None = None  # skip the question unless this is true
    # Answer must be one of these (an IRD list), worked out from earlier answers.
    options: Callable[[Answers], tuple[str, ...]] | None = None
    listed: bool = True  # show the options as a numbered list (else the customer types one)
    search: bool = False  # too many to list: the customer sends words and picks from matches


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
    when: Condition | None = None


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
    options: tuple[str, ...] | None = None  # the allowed answers, when it is a list
    search: bool = False


@dataclass(frozen=True)
class DocumentStep:
    key: str
    label: str
    prompt: str


# ---------- Reusable fields ----------
# Mandatory fields of the IRD TIN registration form (eservices.ird.gov.lk), as
# listed in the IRD guide "How to register as a taxpayer". See
# docs/ird-portal-inspection.md. Dropdown answers (district, activity, purpose
# ...) are kept as the customer wrote them; staff match them to the IRD lists.

FULL_NAME = Field("full_name", "Full name", "What is your full name, exactly as shown on your NIC?", v.validate_person_name)
TITLE = Field(  # a subset of the IRD title list (MR, MRS, MISS, MS, DR, REV, PROF ...)
    "title", "Title", v.numbered("What is your title?", TITLES := ("Mr", "Mrs", "Miss", "Ms", "Dr", "Rev", "Prof")),
    v.choice(TITLES),
)
NAME_WITH_INITIALS = Field(
    "name_with_initials", "Name with initials",
    "What is your name with initials? (for example A.B. Perera)", v.validate_name_with_initials,
)
NIC = Field("nic", "NIC number", "What is your NIC number? (old format like 851234567V, or the new 12-digit number)", v.validate_nic)
DOB = Field("dob", "Date of birth", "What is your date of birth? (DD/MM/YYYY)", v.validate_date)
GENDER = Field("gender", "Gender", v.numbered("What is your gender?", GENDERS := ("Male", "Female")), v.choice(GENDERS))
COUNTRY_OF_BIRTH = Field(
    "country_of_birth", "Country of birth", "In which country were you born?",
    v.free_text(2, 60, "Please send the name of the country."),
)
HOME_ADDRESS = Field("address", "Permanent address", "What is your permanent address?", v.validate_address)
ADDRESS_ON_NIC = Field(
    "address_matches_nic", "Address same as on NIC",
    v.numbered("Is this the same address that is printed on your NIC?", v.YES_NO), v.validate_yes_no,
)
RESIDENTIAL_SAME = Field(
    "residential_same", "Lives at permanent address",
    v.numbered("Do you live at this permanent address?", v.YES_NO), v.validate_yes_no,
)
RESIDENTIAL_ADDRESS = Field(
    "residential_address", "Residential address", "What is the address where you live now?",
    v.validate_address, when=answered("residential_same", "No"),
)
EMAIL = Field("email", "Email", "What is your email address?", v.validate_email)
PHONE = Field(
    "phone",
    "Contact number",
    "What is your contact phone number? Reply SAME to use this WhatsApp number.",
    v.validate_phone,
    allow_same_phone=True,
)
LANGUAGE = Field(
    "preferred_language", "Preferred language",
    v.numbered("Which language should the IRD use with you?", LANGUAGES := ("English", "Sinhala", "Tamil")),
    v.choice(LANGUAGES),
)
# Option texts below match the IRD form's lists (read from the live form on 24 Nov 2026).
CONTACT_MODE = Field(
    "contact_mode", "Preferred way to be contacted",
    v.numbered("How should the IRD contact you? (Mail means letters by post)", MODES := ("Email", "Mail", "SMS")),
    v.choice(MODES),
)
PURPOSES = (
    "Tax purpose", "Income tax clearance", "Stamp duty payment", "Export registration process",
    "Clearing the goods from customs", "Freight forwarding and clearing agents", "Government regulations", "Others",
)
PURPOSE = Field(
    "purpose", "Purpose of registration",
    v.numbered("What do you need the TIN for? Choose the closest:", PURPOSES), v.choice(PURPOSES),
)
PURPOSE_OTHER = Field(
    "purpose_other", "Other purpose", "Please tell us in a few words why you need the TIN.",
    v.free_text(3, 300, "Please tell us in a few words why you need the TIN."), when=answered("purpose", "Others"),
)
RESIDENT_STATUS = Field(
    "resident_status", "Resident status",
    v.numbered("Are you resident in Sri Lanka for tax purposes?", RESIDENCE := ("Resident", "Non-resident")),
    v.choice(RESIDENCE),
)
CITIZENSHIP = Field(
    "citizenship", "Citizenship",
    v.numbered("Are you a Sri Lankan citizen?", CITIZEN := ("Citizen", "Non-citizen")), v.choice(CITIZEN),
)
DUAL_CITIZENSHIP = Field(
    "dual_citizenship", "Dual citizenship",
    v.numbered("Do you have dual citizenship?", v.YES_NO), v.validate_yes_no,
)
DUAL_COUNTRY = Field(
    "dual_country", "Other citizenship", "Which other country are you a citizen of?",
    v.free_text(2, 60, "Please send the name of the country."), when=answered("dual_citizenship", "Yes"),
)
INCOME_SOURCES = Field(
    "income_sources", "Sources of income",
    "What are your sources of income? (for example: business, employment, rent, interest)",
    v.free_text(3, 200, "Please list your sources of income in a few words."),
)
PROFESSIONS = (
    "Accountant", "Architect", "Chef/Cook", "Doctor", "Engineer", "Judge", "Lawyer", "Lecturer", "Pilot",
    "Scientist", "Software engineer", "Systems analyst", "Others", "Not applicable",
)
PROFESSION = Field(
    "profession", "Profession", v.numbered("What is your profession?", PROFESSIONS), v.choice(PROFESSIONS),
)
PROFESSION_OTHER = Field(
    "profession_other", "Other profession", "What is your profession or job?",
    v.free_text(2, 80, "Please send your profession in a few words."), when=answered("profession", "Others"),
)
CIVIL_STATUS = Field(
    "civil_status", "Civil status", v.numbered("What is your civil status?", CIVIL := ("Single", "Married")),
    v.choice(CIVIL),
)
SPOUSE_NAME = Field(
    "spouse_name", "Spouse's name", "What is your spouse's full name?", v.validate_person_name,
    when=answered("civil_status", "Married"),
)
SPOUSE_NIC = Field(
    "spouse_nic", "Spouse's NIC", "What is your spouse's NIC number?", v.validate_nic,
    when=answered("civil_status", "Married"),
)


FROM_OPTIONS = str  # placeholder: fields with options are checked against them instead


def location_fields(about: str) -> tuple[Field, ...]:
    """District, divisional secretariat and Grama Niladhari division of an address,
    from the IRD's own lists, so they match the form exactly. The IRD also asks
    for the province, which follows from the district."""
    return (
        Field("district", "District", f"Which district is {about} in? (for example Colombo, Kandy or Galle)",
              FROM_OPTIONS, options=lambda a: ird.districts(), listed=False),
        Field("ds_division", "Divisional secretariat",
              f"Which divisional secretariat (DS) division is {about} in?",
              FROM_OPTIONS, options=lambda a: ird.ds_divisions(a.get("district"))),
        Field("gn_division", "Grama Niladhari division",
              f"Which Grama Niladhari (GN) division is {about} in? Send its name.",
              FROM_OPTIONS, options=lambda a: ird.gn_divisions(a.get("district"), a.get("ds_division")),
              search=True),
    )


BUSINESS_REG_NO = Field(
    "business_reg_no",
    "Business registration number",
    "What is the business registration number on your business registration certificate?",
    v.validate_reference_text,
)
BUSINESS_ADDRESS = Field("business_address", "Business address", "What is the business address?", v.validate_address)
PRINCIPAL_ACTIVITY = Field(
    "principal_activity", "Main business activity",
    "What is the main activity of the business? Send a few words, for example: grocery, hardware, "
    "restaurant, software, construction.",
    FROM_OPTIONS, options=lambda a: ird.business_activities(), search=True,
)
COMPANY_SALUTATION = Field(  # IRD list (68 options); these are the ones that suit a company
    "salutation", "Letters addressed to",
    v.numbered("Who should IRD letters to the company be addressed to?",
               CO_SAL := ("THE MANAGING DIRECTOR", "THE DIRECTOR", "THE CHAIRMAN", "THE GENERAL MANAGER",
                          "THE SECRETARY")),
    v.choice(CO_SAL),
)
PARTNERSHIP_SALUTATION = Field(
    "salutation", "Letters addressed to",
    v.numbered("Who should IRD letters to the partnership be addressed to?",
               PT_SAL := ("THE MANAGING PARTNER", "THE PRECEDENT PARTNER")),
    v.choice(PT_SAL),
)
COMMENCEMENT = Field(
    "commencement_date", "Date business started", "On what date did the business start? (DD/MM/YYYY)",
    v.validate_future_date,
)
BOI = Field(
    "boi_registered", "Registered with BOI",
    v.numbered("Is the business registered with the Board of Investment (BOI)?", v.YES_NO), v.validate_yes_no,
)
PRIMARY_BUSINESS = Field(
    "primary_business", "Main source of business",
    v.numbered("Is this your main business?", v.YES_NO), v.validate_yes_no,
)


def declarant_fields() -> tuple[Field, ...]:
    """The person who signs the IRD declaration for a company or partnership."""
    return (
        Field("declarant_name", "Declaration signed by",
              "Who will sign the IRD declaration for the business? Send their full name.", v.validate_person_name),
        Field("declarant_designation", "Signer's position",
              "What is their position? (for example Director or Managing Partner)",
              v.free_text(2, 60, "Please send their position, for example Director.")),
        Field("declarant_phone", "Signer's phone", "What is their phone number?", v.validate_phone),
    )


PERSON_NAME = Field("name", "Full name", "full name, exactly as shown on the NIC?", v.validate_person_name)
PERSON_NIC = Field("nic", "NIC number", "NIC number?", v.validate_nic)

NIC_FRONT = Document("nic_front", "NIC (front)", "Please send a clear photo of the FRONT of your NIC.")
NIC_BACK = Document("nic_back", "NIC (back)", "Please send a clear photo of the BACK of your NIC.")
PROOF_OF_ADDRESS = Document(
    "proof_of_address", "Proof of address",
    "Your address is different from your NIC, so the IRD needs proof of address. Please send a utility bill, "
    "bank statement or pass book page, or a Grama Niladhari certificate showing your address.",
    when=answered("address_matches_nic", "No"),
)
BUSINESS_CERT = Document(
    "business_registration_certificate",
    "Business registration certificate",
    "Please send your business registration certificate (photo or PDF).",
)

PERSON_ITEMS: tuple[Field, ...] = (
    FULL_NAME, TITLE, NAME_WITH_INITIALS, NIC, DOB, GENDER, COUNTRY_OF_BIRTH,
    RESIDENT_STATUS, CITIZENSHIP, DUAL_CITIZENSHIP, DUAL_COUNTRY, CIVIL_STATUS, SPOUSE_NAME, SPOUSE_NIC,
    PROFESSION, PROFESSION_OTHER, INCOME_SOURCES,
    HOME_ADDRESS, *location_fields("your permanent address"), ADDRESS_ON_NIC, RESIDENTIAL_SAME, RESIDENTIAL_ADDRESS,
)
CONTACT_ITEMS: tuple[Field, ...] = (EMAIL, PHONE, LANGUAGE, CONTACT_MODE, PURPOSE, PURPOSE_OTHER)


FLOWS: dict[RegistrationType, Flow] = {
    RegistrationType.INDIVIDUAL: Flow(
        RegistrationType.INDIVIDUAL,
        "Individual",
        (*PERSON_ITEMS, *CONTACT_ITEMS),
        (NIC_FRONT, NIC_BACK, PROOF_OF_ADDRESS),
    ),
    # The IRD registers a sole proprietor as an individual with a business added.
    RegistrationType.SOLE_PROPRIETORSHIP: Flow(
        RegistrationType.SOLE_PROPRIETORSHIP,
        "Sole Proprietorship",
        (
            *PERSON_ITEMS,
            Field("business_name", "Business name", "What is the registered name of your business?", v.validate_organisation_name),
            BUSINESS_REG_NO,
            BUSINESS_ADDRESS,
            PRINCIPAL_ACTIVITY,
            COMMENCEMENT,
            BOI,
            PRIMARY_BUSINESS,
            *CONTACT_ITEMS,
        ),
        (NIC_FRONT, NIC_BACK, PROOF_OF_ADDRESS, BUSINESS_CERT),
    ),
    RegistrationType.PARTNERSHIP: Flow(
        RegistrationType.PARTNERSHIP,
        "Partnership",
        (
            Field("partnership_name", "Partnership name", "What is the registered name of the partnership?", v.validate_organisation_name),
            PARTNERSHIP_SALUTATION,
            BUSINESS_REG_NO,
            BUSINESS_ADDRESS,
            *location_fields("the business address"),
            PRINCIPAL_ACTIVITY,
            COMMENCEMENT,
            BOI,
            Field("boi_start", "BOI start date", "What is the BOI start date? (DD/MM/YYYY)", v.validate_date,
                  when=answered("boi_registered", "Yes")),
            Field("boi_end", "BOI end date", "What is the BOI end date? (DD/MM/YYYY)", v.validate_future_date,
                  when=answered("boi_registered", "Yes")),
            Group("partners", "Partner", "How many partners are there? (reply with a number)", 2, (PERSON_NAME, PERSON_NIC)),
            *CONTACT_ITEMS,
            *declarant_fields(),
        ),
        (
            Document("business_registration_certificate", "Partnership registration certificate",
                     "Please send the partnership registration certificate (photo or PDF)."),
            Document("partner_nic", "NIC", "Please send a photo or PDF of {who}'s NIC, showing both sides.", per_group="partners"),
        ),
    ),
    RegistrationType.PRIVATE_LIMITED_COMPANY: Flow(
        RegistrationType.PRIVATE_LIMITED_COMPANY,
        "Private Limited Company",
        (
            Field("company_name", "Company name", "What is the registered company name?", v.validate_organisation_name),
            COMPANY_SALUTATION,
            Field(
                "company_reg_no",
                "Company registration number",
                "What is the company registration number? (starts with PV, for example PV 12345)",
                v.validate_company_reg,
            ),
            Field("incorporation_date", "Date of incorporation",
                  "What is the date of incorporation on the certificate? (DD/MM/YYYY)", v.validate_date),
            COMMENCEMENT,
            PRINCIPAL_ACTIVITY,
            Field("registered_address", "Registered address", "What is the company's registered address?", v.validate_address),
            *location_fields("the registered address"),
            Field("address_changed", "Registered address changed",
                  v.numbered("Has the registered address changed since the company was incorporated?", v.YES_NO),
                  v.validate_yes_no),
            BOI,
            Field("boi_start", "BOI start date", "What is the BOI start date? (DD/MM/YYYY)", v.validate_date,
                  when=answered("boi_registered", "Yes")),
            Field("boi_end", "BOI end date", "What is the BOI end date? (DD/MM/YYYY)", v.validate_future_date,
                  when=answered("boi_registered", "Yes")),
            Field("has_parent", "Has a parent company",
                  v.numbered("Does the company have a parent company?", v.YES_NO), v.validate_yes_no),
            Field("parent_location", "Parent company is",
                  v.numbered("Is the parent company local or foreign?", PARENTS := ("Local", "Foreign")),
                  v.choice(PARENTS), when=answered("has_parent", "Yes")),
            Field("parent_reference", "Parent company ROC or TIN",
                  "What is the parent company's registration number (ROC) or TIN?", v.validate_reference_text,
                  when=answered("has_parent", "Yes")),
            Group("directors", "Director", "How many directors does the company have? (reply with a number)", 1, (PERSON_NAME, PERSON_NIC)),
            *CONTACT_ITEMS,
            *declarant_fields(),
        ),
        (
            Document(
                "certificate_of_incorporation",
                "Certificate of incorporation",
                "Please send the certificate of incorporation (photo or PDF).",
            ),
            Document("form_01", "Form 01 / 05 / 40",
                     "Please send Form 01 (or Form 05 or 40), certified by the Registrar of Companies."),
            Document("form_20", "Form 20s",
                     "Please send all Form 20s certified by the Registrar of Companies (one PDF is best)."),
            Document("articles_of_association", "Articles of Association",
                     "Please send the company's Articles of Association (PDF)."),
            Document("form_13", "Form 13",
                     "Please send Form 13 (change of registered address), certified by the Registrar of Companies.",
                     when=answered("address_changed", "Yes")),
            Document("boi_certificate", "BOI certificate and agreement",
                     "Please send the BOI registration certificate and the BOI agreement.",
                     when=answered("boi_registered", "Yes")),
            Document("director_nic", "NIC", "Please send a photo or PDF of {who}'s NIC, showing both sides.", per_group="directors"),
        ),
    ),
}


def _step(item: Field, answers: Answers) -> Step:
    if item.options is None:
        return Step(item.key, item.label, item.prompt, item.validate, item.allow_same_phone)
    opts = item.options(answers)
    if item.search:
        return Step(item.key, item.label, item.prompt, v.choice(opts), options=opts, search=True)
    prompt = v.numbered(item.prompt, opts) if item.listed else item.prompt
    return Step(item.key, item.label, prompt, v.choice(opts, error=None if item.listed else item.prompt),
                options=opts)


def _who(group: Group, index: int, count: int) -> str:
    return f"{group.item_label} {index + 1}" if count > 1 else group.item_label.lower()


def field_steps(flow: Flow, answers: dict[str, str | int]) -> Iterator[Step]:
    """All question steps, in order. Group members appear once the count is known."""
    for item in flow.items:
        if isinstance(item, Field):
            if item.when is not None and not item.when(answers):
                continue
            yield _step(item, answers)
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
        if doc.when is not None and not doc.when(answers):
            continue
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
