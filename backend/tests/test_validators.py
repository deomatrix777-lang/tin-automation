from datetime import date

import pytest

from app.domain.validators import (
    ValidationError,
    parse_nic,
    validate_company_reg,
    validate_count,
    validate_date,
    validate_email,
    validate_person_name,
    validate_phone,
)

TODAY = date(2026, 11, 24)


@pytest.mark.parametrize(
    "raw, number, birth, gender",
    [
        ("851234567V", "851234567V", date(1985, 5, 2), "M"),
        ("857234567v", "857234567V", date(1985, 8, 10), "F"),
        ("199012300123", "199012300123", date(1990, 5, 2), "M"),
        ("8512 34567 V", "851234567V", date(1985, 5, 2), "M"),
        ("850591234V", "850591234V", date(1985, 2, 28), "M"),
    ],
)
def test_parse_valid_nic(raw, number, birth, gender):
    info = parse_nic(raw, today=TODAY)
    assert (info.number, info.birth_date, info.gender) == (number, birth, gender)


@pytest.mark.parametrize(
    "raw",
    [
        "12345",
        "85123456V",  # too short
        "850601234V",  # 29 Feb in 1985, not a leap year
        "853701234V",  # day 370 does not exist
        "203012301234",  # birth year in the future
    ],
)
def test_parse_invalid_nic(raw):
    with pytest.raises(ValidationError):
        parse_nic(raw, today=TODAY)


def test_leap_day_nic_in_leap_year():
    assert parse_nic("200006001234", today=TODAY).birth_date == date(2000, 2, 29)


@pytest.mark.parametrize(
    "raw, expected",
    [("02/05/1985", "1985-05-02"), ("2-5-1985", "1985-05-02"), ("1985-05-02", "1985-05-02")],
)
def test_dates(raw, expected):
    assert validate_date(raw, today=TODAY) == expected


@pytest.mark.parametrize("raw", ["31/02/1990", "1985/05/02", "01/01/2030", "yesterday"])
def test_bad_dates(raw):
    with pytest.raises(ValidationError):
        validate_date(raw, today=TODAY)


@pytest.mark.parametrize(
    "raw", ["0771234567", "077 123 4567", "94771234567", "+94 77 123 4567"]
)
def test_phone_normalised(raw):
    assert validate_phone(raw) == "+94771234567"


@pytest.mark.parametrize("raw", ["12345", "0071234567", "+447700900123"])
def test_bad_phone(raw):
    with pytest.raises(ValidationError):
        validate_phone(raw)


def test_email():
    assert validate_email(" John@Example.COM ") == "john@example.com"
    with pytest.raises(ValidationError):
        validate_email("john@")


def test_name_rejects_digits():
    assert validate_person_name("  John   Perera ") == "John Perera"
    with pytest.raises(ValidationError):
        validate_person_name("J0hn")


def test_company_reg():
    assert validate_company_reg("pv 12345") == "PV12345"
    with pytest.raises(ValidationError):
        validate_company_reg("12345")


def test_count_bounds():
    assert validate_count("3", minimum=2) == 3
    with pytest.raises(ValidationError):
        validate_count("1", minimum=2)
