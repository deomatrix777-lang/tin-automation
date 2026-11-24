"""Validation and normalisation for answers customers type on WhatsApp.

Each validator returns the cleaned value or raises ValidationError with a
message that is safe to send back to the customer.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta


class ValidationError(ValueError):
    pass


# ---------- NIC ----------

_OLD_NIC = re.compile(r"^(\d{2})(\d{3})(\d{4})([VX])$")
_NEW_NIC = re.compile(r"^(\d{4})(\d{3})(\d{5})$")


@dataclass(frozen=True)
class NicInfo:
    number: str
    birth_date: date
    gender: str  # "M" or "F"


def parse_nic(raw: str, today: date | None = None) -> NicInfo:
    """Parse a Sri Lankan NIC (old 9 digits + V/X, or new 12 digits).

    The NIC encodes the birth year and the day of the year, with 500 added for
    women. The day count treats every year as having 29 February.
    """
    today = today or date.today()
    number = re.sub(r"[\s-]", "", raw).upper()

    if m := _OLD_NIC.match(number):
        year, day = 1900 + int(m.group(1)), int(m.group(2))
    elif m := _NEW_NIC.match(number):
        year, day = int(m.group(1)), int(m.group(2))
    else:
        raise ValidationError(
            "That NIC number is not valid. Use the old format (9 digits and V or X, "
            "like 851234567V) or the new 12-digit format."
        )

    gender = "M"
    if day > 500:
        gender, day = "F", day - 500
    if not 1 <= day <= 366:
        raise ValidationError("That NIC number is not valid. Please check it and send it again.")

    in_leap_year = date(2000, 1, 1) + timedelta(days=day - 1)
    try:
        birth_date = date(year, in_leap_year.month, in_leap_year.day)
    except ValueError:
        raise ValidationError("That NIC number is not valid. Please check it and send it again.")

    if year < 1900 or birth_date > today:
        raise ValidationError("That NIC number is not valid. Please check it and send it again.")
    return NicInfo(number=number, birth_date=birth_date, gender=gender)


def validate_nic(raw: str) -> str:
    return parse_nic(raw).number


# ---------- Dates ----------

_DATE_FORMATS = (
    re.compile(r"^(?P<d>\d{1,2})[/.\-](?P<m>\d{1,2})[/.\-](?P<y>\d{4})$"),
    re.compile(r"^(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})$"),
)


def validate_date(raw: str, today: date | None = None) -> str:
    """Accept DD/MM/YYYY (or - / .) and YYYY-MM-DD. Returns ISO YYYY-MM-DD."""
    today = today or date.today()
    text = raw.strip()
    for pattern in _DATE_FORMATS:
        if m := pattern.match(text):
            try:
                value = date(int(m["y"]), int(m["m"]), int(m["d"]))
            except ValueError:
                break
            if value.year < 1900 or value > today:
                raise ValidationError("That date is not possible. Please check it.")
            return value.isoformat()
    raise ValidationError("Please send the date as DD/MM/YYYY, for example 02/05/1985.")


# ---------- Contact details ----------

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def validate_email(raw: str) -> str:
    value = raw.strip().lower()
    if len(value) > 254 or not _EMAIL.match(value):
        raise ValidationError("That email address does not look right. Please send it again.")
    return value


def validate_phone(raw: str) -> str:
    """Sri Lankan numbers: 0771234567, 94771234567 or +94771234567 → +94771234567."""
    digits = re.sub(r"[\s\-()]", "", raw)
    if digits.startswith("+94"):
        local = digits[3:]
    elif digits.startswith("94") and len(digits) == 11:
        local = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        local = digits[1:]
    else:
        local = ""
    if not re.fullmatch(r"[1-9]\d{8}", local):
        raise ValidationError(
            "Please send a Sri Lankan phone number, like 0771234567 or +94771234567."
        )
    return "+94" + local


# ---------- Names, addresses, registration numbers ----------


def _squash(raw: str) -> str:
    return re.sub(r"\s+", " ", raw).strip()


def validate_person_name(raw: str) -> str:
    value = _squash(raw)
    if not 2 <= len(value) <= 150 or re.search(r"\d", value):
        raise ValidationError("Please send the full name as shown on the NIC, without numbers.")
    return value


def validate_organisation_name(raw: str) -> str:
    value = _squash(raw)
    if not 2 <= len(value) <= 200:
        raise ValidationError("Please send the full registered name.")
    return value


def validate_address(raw: str) -> str:
    value = _squash(raw)
    if not 10 <= len(value) <= 300:
        raise ValidationError(
            "Please send the full address, including house number, street and city."
        )
    return value


def validate_reference_text(raw: str) -> str:
    value = _squash(raw).upper()
    if not 3 <= len(value) <= 50:
        raise ValidationError("Please send the registration number exactly as on the certificate.")
    return value


def validate_company_reg(raw: str) -> str:
    """Private limited company numbers, for example PV 12345 → PV12345."""
    value = re.sub(r"[\s\-/]", "", raw).upper()
    if not re.fullmatch(r"PV\d{1,8}", value):
        raise ValidationError(
            "Company registration numbers start with PV, for example PV 12345. "
            "Please check the certificate of incorporation."
        )
    return value


def validate_count(raw: str, minimum: int = 1, maximum: int = 20) -> int:
    text = raw.strip()
    if not text.isdigit() or not minimum <= int(text) <= maximum:
        raise ValidationError(f"Please reply with a number from {minimum} to {maximum}.")
    return int(text)


def validate_future_date(raw: str) -> str:
    """Like validate_date, but up to 5 years ahead is allowed (e.g. a BOI end date
    or a business that starts soon)."""
    today = date.today()
    return validate_date(raw, today=today.replace(year=today.year + 5))


def free_text(min_len: int, max_len: int, message: str):
    """Short free text such as a divisional secretariat or a job title."""

    def validate(raw: str) -> str:
        value = _squash(raw)
        if not min_len <= len(value) <= max_len:
            raise ValidationError(message)
        return value

    return validate


def validate_name_with_initials(raw: str) -> str:
    """For example "A.B. Perera" or "A B Perera"."""
    value = _squash(raw)
    if not 3 <= len(value) <= 100 or re.search(r"\d", value) or " " not in value:
        raise ValidationError(
            "Please send your name with initials, for example A.B. Perera."
        )
    return value


# ---------- Fixed choices ----------


def choice(options: tuple[str, ...]):
    """Accept the option's number (1, 2, ...) or its text, any case. Returns the option text."""
    by_text = {o.casefold(): o for o in options}

    def validate(raw: str) -> str:
        text = _squash(raw).casefold().rstrip(".")
        if text.isdigit() and 1 <= int(text) <= len(options):
            return options[int(text) - 1]
        if text in by_text:
            return by_text[text]
        raise ValidationError("Please reply with one of the numbers below.")

    return validate


def numbered(question: str, options: tuple[str, ...]) -> str:
    """A question followed by its numbered options, for WhatsApp."""
    return question + "\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(options, start=1))


YES_NO = ("Yes", "No")
validate_yes_no = choice(YES_NO)

PROVINCES = (
    "Western", "Central", "Southern", "Northern", "Eastern",
    "North Western", "North Central", "Uva", "Sabaragamuwa",
)
DISTRICTS = (
    "Ampara", "Anuradhapura", "Badulla", "Batticaloa", "Colombo", "Galle", "Gampaha",
    "Hambantota", "Jaffna", "Kalutara", "Kandy", "Kegalle", "Kilinochchi", "Kurunegala",
    "Mannar", "Matale", "Matara", "Monaragala", "Mullaitivu", "Nuwara Eliya", "Polonnaruwa",
    "Puttalam", "Ratnapura", "Trincomalee", "Vavuniya",
)
DISTRICT_PROVINCE = {
    "Colombo": "Western", "Gampaha": "Western", "Kalutara": "Western",
    "Kandy": "Central", "Matale": "Central", "Nuwara Eliya": "Central",
    "Galle": "Southern", "Matara": "Southern", "Hambantota": "Southern",
    "Jaffna": "Northern", "Kilinochchi": "Northern", "Mannar": "Northern",
    "Mullaitivu": "Northern", "Vavuniya": "Northern",
    "Ampara": "Eastern", "Batticaloa": "Eastern", "Trincomalee": "Eastern",
    "Kurunegala": "North Western", "Puttalam": "North Western",
    "Anuradhapura": "North Central", "Polonnaruwa": "North Central",
    "Badulla": "Uva", "Monaragala": "Uva",
    "Kegalle": "Sabaragamuwa", "Ratnapura": "Sabaragamuwa",
}
validate_district = choice(DISTRICTS)
