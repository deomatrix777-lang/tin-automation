"""What to type into the IRD TIN registration form for one registration.

Pure data, no browser. The labels come from the IRD guide "How to register as
a taxpayer" (see docs/ird-portal-inspection.md) and must be checked on the
live form with `python -m app.ird inspect`.

Rules:
- Only values the customer gave us (or that follow directly from them, like
  the province from the district) are typed. Nothing is guessed.
- A value with no answer is listed as missing, never filled with a default.
- Parts of the form that need judgement or a pop-up dialog (businesses,
  directors, the declaration) are listed for staff to enter by hand.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from app.domain.ird_lists import province_of

Kind = Literal["text", "date", "dropdown", "radio", "title_text", "autocomplete"]

# Registration type dropdown on the first screen: our type → IRD option text.
IRD_REGISTRATION_TYPE = {
    "INDIVIDUAL": "INDIVIDUAL LOCAL",
    "SOLE_PROPRIETORSHIP": "INDIVIDUAL LOCAL",  # business is added inside the individual form
    "PARTNERSHIP": "PARTNERSHIP",
    "PRIVATE_LIMITED_COMPANY": "REGISTERED COMPANY",
}

SUPPORTING_DOCUMENT = "SUPPORTING DOCUMENT"
# Our document → "Sub Document Type" options to try, in order. Only an exact
# (case and punctuation insensitive) match is used; otherwise staff upload it.
# Lists on the live forms (24 Nov 2026):
#   individual:  NATIONAL IDENTITY CARD, OTHER SUPPORTING DOCUMENTS, CERTIFICATION, ...
#   partnership: BUSINESS REGISTRATION, NATIONAL IDENTITY CARD, OTHER SUPPORTING DOCUMENTS, ...
#   company:     ARTICALS OF ASSOCIATION (IRD's spelling), FORM 01, FORM 2A/2C/2D, FORM 40/41/42,
#                MEMORANDUM OF ASSOCIATION, NATIONAL IDENTITY CARD, OTHER SUPPORTING DOCUMENTS, ...
# Where we cannot tell which IRD form a paper is (e.g. which certificate of
# incorporation form, or Form 01 vs 05 vs 40), OTHER SUPPORTING DOCUMENTS is
# used and staff can change it during review.
OTHER = "OTHER SUPPORTING DOCUMENTS"
SUB_DOCUMENT_TYPES: dict[str, tuple[str, ...]] = {
    "nic_front": ("NATIONAL IDENTITY CARD",),
    "nic_back": ("NATIONAL IDENTITY CARD",),
    "partner_nic": ("NATIONAL IDENTITY CARD",),
    "director_nic": ("NATIONAL IDENTITY CARD",),
    "proof_of_address": (OTHER,),
    "business_registration_certificate": ("BUSINESS REGISTRATION", OTHER),
    "certificate_of_incorporation": (OTHER,),
    "form_01": (OTHER,),
    "form_20": (OTHER,),
    "form_13": (OTHER,),
    "articles_of_association": ("ARTICALS OF ASSOCIATION", "ARTICLES OF ASSOCIATION", OTHER),
    "boi_certificate": (OTHER,),
}

# Element ids on the INDIVIDUAL LOCAL form (read from the live form, 24 Nov 2026).
IND = "TaxpayerDetail_IndividualLocalModel_TaxpayerIndividualModel_"
OFFICIAL = "TaxpayerDetail_IndividualLocalModel_TaxpayerOfficialAddressModel_"
CITY = "TaxpayerDetail_AdditionalCityAddressModel_"
REGISTERED = "TaxpayerDetail_TaxpayerRegisteredAddressModel_"
CONTACT = "TaxpayerDetail_IndividualLocalModel_TaxpayerContactModel_"
FAMILY = "TaxpayerDetail_IndividualLocalModel_FamilyModel_"
COMMON = "TaxpayerDetail_IntranetRegistrationCommonModel_"
# REGISTERED COMPANY and PARTNERSHIP forms (read from the live form, 24 Nov 2026).
COMPANY = "TaxpayerDetail_RegisteredCompanyModel_RegisteredCompanyInformationModel_"
COMPANY_CONTACT = "TaxpayerDetail_RegisteredCompanyModel_TaxpayerCompanyContactModel_"
PARTNERSHIP_INFO = "TaxpayerDetail_PartnershipModel_PartnershipInformationModel_"
PARTNERSHIP_CONTACT = "TaxpayerDetail_PartnershipModel_TaxpayerCommonContactModel_"


@dataclass(frozen=True)
class FieldFill:
    label: str  # label text on the form, without the "*"
    kind: Kind
    value: Any  # str, or (title, text) for title_text; None = missing
    source: str  # where the value comes from, for the report
    section: str | None = None  # heading of the box the label is in, when labels repeat
    # Element ids on the live form, tried before the label (dropdown first for title_text).
    ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Upload:
    doc_key: str
    label: str
    sub_types: tuple[str, ...]


@dataclass
class FormPlan:
    customer_ref: str
    registration_type: str  # IRD option text
    fills: list[FieldFill] = field(default_factory=list)
    uploads: list[Upload] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)  # for staff, in plain words

    @property
    def missing(self) -> list[FieldFill]:
        return [f for f in self.fills if f.value in (None, "")]


# Top-to-bottom order of the fields on the live forms (24 Nov 2026).
FORM_ORDER = (
    "Applicant reference No.", "Salutation", "Full name of applicant (English)", "Name of company (English)",
    "Name of business (English)", "Name with initials (English)", "Company type", "Date of incorporation",
    "Date of birth", "Country of birth", "Gender", "Date of commencement", "Principal activity of business",
    "Preferred language", "Preferred mode of communication", "Resident status", "Citizenship",
    "Dual citizenship", "Dual citizenship country", "Profession", "Profession (other)", "BOI registered",
    "BOI start date", "BOI end date", "Do you have a parent company?", "Address (English)", "Province",
    "District", "Divisional secretariat", "Grama niladhari divisions", "Mobile", "Email address",
    "Civil status", "Name of spouse", "NIC of spouse", "Purpose of registration", "Purpose remarks",
)


def ird_phone(value: str | None) -> str | None:
    """+94771234567 → 0771234567 (the format on IRD's forms)."""
    if value and value.startswith("+94") and len(value) == 12:
        return "0" + value[3:]
    return value


def ird_date(iso: str | None) -> str | None:
    """The IRD date pickers use yyyy-MM-dd (seen in the live form's scripts), the
    same as we store. A date in any other format makes the IRD site fail."""
    return iso or None


def _people_note(d: dict[str, Any], group: str, role: str) -> list[str]:
    return [
        f"Add {role} {i + 1}: search by NIC {p.get('nic')} ({p.get('name')}), check the details shown, then Save."
        for i, p in enumerate(d.get(group, []))
    ]


def build_plan(customer: dict[str, Any], documents: list[dict[str, Any]]) -> FormPlan:
    ctype = customer["customer_type"]
    d = customer.get("details") or {}
    plan = FormPlan(customer["reference"], IRD_REGISTRATION_TYPE[ctype])

    if ctype in ("INDIVIDUAL", "SOLE_PROPRIETORSHIP"):
        lives_elsewhere = d.get("residential_same") == "No"
        F = FieldFill
        plan.fills += [
            F("Applicant reference No.", "title_text", ("NIC", d.get("nic")) if d.get("nic") else None, "nic",
              ids=(IND + "EntityIdCode", IND + "EntityId")),
            F("Full name of applicant (English)", "text", d.get("full_name"), "full_name", ids=(IND + "FullName",)),
            F("Name with initials (English)", "title_text",
              (d.get("title"), d.get("name_with_initials")) if d.get("name_with_initials") else None,
              "title + name_with_initials", ids=(IND + "NameWithInitialsCode", IND + "NameWithInitials")),
            F("Date of birth", "date", ird_date(d.get("dob")), "dob", ids=(IND + "BirthDate",)),
            F("Country of birth", "dropdown", d.get("country_of_birth"), "country_of_birth",
              ids=(IND + "BirthCountryCode",)),
            F("Gender", "dropdown", d.get("gender"), "gender", ids=(IND + "GenderCode",)),
            F("Resident status", "dropdown", d.get("resident_status"), "resident_status",
              ids=(IND + "ResidentStatus",)),
            F("Citizenship", "dropdown", d.get("citizenship"), "citizenship", ids=(IND + "Citizenship",)),
            F("Dual citizenship", "radio", d.get("dual_citizenship"), "dual_citizenship",
              ids=("DualCitizenship_Y", "DualCitizenship_N")),
            F("Profession", "dropdown", d.get("profession"), "profession", ids=(IND + "Profession",)),
            F("Civil status", "radio", d.get("civil_status"), "civil_status",
              ids=("MarriedIN_SINGLE", "MarriedIN_MARRIED")),
            F("Address (English)", "text", d.get("address"), "address", "PERMANENT ADDRESS",
              ids=(OFFICIAL + "StreetName1",)),
            F("Province", "dropdown", province_of(d.get("district")), "province (from district)",
              ids=(CITY + "ProvinceCode",)),
            F("District", "dropdown", d.get("district"), "district", ids=(CITY + "DistrictCode",)),
            F("Divisional secretariat", "dropdown", d.get("ds_division"), "ds_division",
              ids=(CITY + "DivisionalSecretariatCode",)),
            F("Grama niladhari divisions", "dropdown", d.get("gn_division"), "gn_division",
              ids=(CITY + "GramaNiladhariDivisionsCode",)),
            F("Address (English)", "text",
              d.get("residential_address") if lives_elsewhere else d.get("address"),
              "residential_address" if lives_elsewhere else "address (lives there)", "RESIDENTIAL ADDRESS",
              ids=(REGISTERED + "StreetName1",)),
            F("Mobile", "text", ird_phone(d.get("phone")), "phone", ids=(CONTACT + "MobileNo",)),
            F("Email address", "text", d.get("email"), "email", ids=(CONTACT + "Email",)),
            F("Preferred language", "dropdown", d.get("preferred_language"), "preferred_language",
              ids=(IND + "PreferredLanguageCode",)),
            F("Preferred mode of communication", "dropdown", d.get("contact_mode"), "contact_mode",
              ids=(IND + "PreferredModeCommunicationCode",)),
            F("Purpose of registration", "dropdown", d.get("purpose"), "purpose",
              ids=(COMMON + "RegistrationPurposeCode",)),
        ]
        if d.get("dual_citizenship") == "Yes":
            plan.fills.append(F("Dual citizenship country", "dropdown", d.get("dual_country"), "dual_country",
                                ids=(IND + "DualCitizenCountry",)))
        if d.get("profession") == "Others":
            plan.fills.append(F("Profession (other)", "text", d.get("profession_other"), "profession_other",
                                ids=(IND + "ProfessionOther",)))
        if d.get("civil_status") == "Married":
            plan.fills += [
                F("Name of spouse", "text", d.get("spouse_name"), "spouse_name", ids=(FAMILY + "SpouseName",)),
                F("NIC of spouse", "text", d.get("spouse_nic"), "spouse_nic", ids=(FAMILY + "SpouseNIC",)),
            ]
        if d.get("purpose") == "Others":
            plan.fills.append(F("Purpose remarks", "text", d.get("purpose_other"), "purpose_other",
                                ids=(COMMON + "OtherRegistrationPurpose",)))
        plan.manual.append(
            f"Tick Source of income to match what the customer said: \"{d.get('income_sources') or '-'}\"."
        )
        if ctype == "SOLE_PROPRIETORSHIP":
            plan.manual.append(
                "Click Add Business and enter: name {business_name}; registration no. {business_reg_no}; "
                "main activity {principal_activity} (as listed by the IRD); started "
                "{commencement}; BOI registered {boi}; main business {primary}; address {business_address}. "
                "Then Save.".format(
                    business_name=d.get("business_name"), business_reg_no=d.get("business_reg_no"),
                    principal_activity=d.get("principal_activity"), commencement=ird_date(d.get("commencement_date")),
                    boi=d.get("boi_registered"), primary=d.get("primary_business"),
                    business_address=d.get("business_address"),
                )
            )
    else:
        is_company = ctype == "PRIVATE_LIMITED_COMPANY"
        m = COMPANY if is_company else PARTNERSHIP_INFO
        contact = COMPANY_CONTACT if is_company else PARTNERSHIP_CONTACT
        reg_key = "company_reg_no" if is_company else "business_reg_no"
        boi = d.get("boi_registered")
        F = FieldFill
        plan.fills += [
            F("Applicant reference No.", "title_text",
              ("ROC" if is_company else "BR", d.get(reg_key)) if d.get(reg_key) else None, reg_key,
              ids=(m + "EntityIdCode", m + "EntityId")),
            F("Name of company (English)" if is_company else "Name of business (English)", "text",
              d.get("company_name" if is_company else "partnership_name"),
              "company_name" if is_company else "partnership_name", ids=(m + "EntityName",)),
            F("Date of commencement", "date", ird_date(d.get("commencement_date")), "commencement_date",
              ids=(m + "CommencementDate",)),
            F("Preferred language", "dropdown", d.get("preferred_language"), "preferred_language",
              ids=(m + "PreferredLanguageCode",)),
            F("Preferred mode of communication", "dropdown", d.get("contact_mode"), "contact_mode",
              ids=(m + ("PrefContactMode" if is_company else "PreferredModeCommunicationCode"),)),
            F("BOI registered", "radio", boi, "boi_registered", ids=("BoiRegisteredIn_Y", "BoiRegisteredIn_N")),
            F("Address (English)", "text", d.get("registered_address" if is_company else "business_address"),
              "registered_address" if is_company else "business_address", ids=(REGISTERED + "StreetName1",)),
            F("Province", "dropdown", province_of(d.get("district")), "province (from district)",
              ids=(CITY + "ProvinceCode",)),
            F("District", "dropdown", d.get("district"), "district", ids=(CITY + "DistrictCode",)),
            F("Divisional secretariat", "dropdown", d.get("ds_division"), "ds_division",
              ids=(CITY + "DivisionalSecretariatCode",)),
            F("Grama niladhari divisions", "dropdown", d.get("gn_division"), "gn_division",
              ids=(CITY + "GramaNiladhariDivisionsCode",)),
            F("Mobile", "text", ird_phone(d.get("phone")), "phone", ids=(contact + "MobileNo",)),
            F("Email address", "text", d.get("email"), "email", ids=(contact + "Email",)),
            F("Purpose of registration", "dropdown", d.get("purpose"), "purpose",
              ids=(COMMON + "RegistrationPurposeCode",)),
        ]
        if d.get("purpose") == "Others":
            plan.fills.append(F("Purpose remarks", "text", d.get("purpose_other"), "purpose_other",
                                ids=(COMMON + "OtherRegistrationPurpose",)))
        if is_company:
            plan.fills += [
                # We only register private limited companies, so this is not a guess.
                F("Company type", "dropdown", "PRIVATE LIMITED", "registration type", ids=(m + "CompanyCode",)),
                F("Date of incorporation", "date", ird_date(d.get("incorporation_date")), "incorporation_date",
                  ids=(m + "InCorporationDate",)),
                F("Do you have a parent company?", "radio", d.get("has_parent"), "has_parent",
                  ids=("DoYouHaveaParentCompany_Y", "DoYouHaveaParentCompany_N")),
            ]
            if d.get("has_parent") == "Yes":
                plan.manual.append(
                    f"Parent company: {d.get('parent_location')}, ROC/TIN {d.get('parent_reference')}."
                )
        if boi == "Yes":  # these appear once BOI = Yes is ticked (ticked above)
            plan.fills += [
                F("BOI start date", "date", ird_date(d.get("boi_start")), "boi_start", ids=(m + "BoiStartDate",)),
                F("BOI end date", "date", ird_date(d.get("boi_end")), "boi_end", ids=(m + "BoiEndDate",)),
            ]
        # Type-ahead boxes. The second id is the 6-digit code box the IRD page fills
        # when an activity is chosen; it is read back to confirm the choice took.
        plan.fills += [
            F("Salutation", "autocomplete", d.get("salutation"), "salutation", ids=(m + "NameWithInitialsCode",)),
            F("Principal activity of business", "autocomplete", d.get("principal_activity"), "principal_activity",
              ids=(m + "BusinessActivityModel_BusinessActivityDesc", m + "BusinessActivityModel_ActivityCode2")),
        ]
        plan.manual += _people_note(d, "directors" if is_company else "partners",
                                    "director" if is_company else "partner")
        plan.manual.append(
            f"Declaration (on the summary page): name {d.get('declarant_name')}, "
            f"designation {d.get('declarant_designation')}, contact {ird_phone(d.get('declarant_phone'))}."
        )

    # Fill in the order the form shows the fields, so the page's own checks
    # (e.g. "Salutation is required") are not set off by a field that comes later.
    order = {label: i for i, label in enumerate(FORM_ORDER)}
    plan.fills.sort(key=lambda f: order.get(f.label, len(order)))

    for doc in documents:
        base = doc["doc_key"].split(".")[0]
        sub_types = SUB_DOCUMENT_TYPES.get(base, ())
        if sub_types:
            plan.uploads.append(Upload(doc["doc_key"], doc.get("label", doc["doc_key"]), sub_types))
        else:
            plan.manual.append(f"Upload {doc.get('label', doc['doc_key'])} yourself and choose its document type.")
    return plan
