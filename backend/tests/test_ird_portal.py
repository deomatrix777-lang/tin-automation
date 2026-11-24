"""The browser driver against a local copy of the form (tests/fixtures/ird_form.html).

Runs headless with the installed Google Chrome; skipped if Chrome is missing.
"""

import shutil
from pathlib import Path

import pytest

from app.ird.plan import FieldFill, Upload
from app.ird.portal import PlaywrightPortal

FORM = Path(__file__).parent / "fixtures" / "ird_form.html"


@pytest.fixture
async def portal():
    try:
        p = await PlaywrightPortal.launch(headless=True)
    except Exception as err:  # Chrome or Playwright not installed
        pytest.skip(f"Chrome not available: {err}")
    p.settle_ms = 0
    yield p
    await p.close()


async def open_form(portal: PlaywrightPortal):
    result = await portal.open_registration("individual local", url=FORM.as_uri())
    assert result.status == "filled"
    # A person types the CAPTCHA and clicks Next; the test does it here.
    await portal.page.click("#captchaNext")
    await portal.wait_for_form(timeout_s=5)


def fill(label, kind, value, section=None):
    return FieldFill(label, kind, value, "test", section)


async def test_fills_text_dropdowns_sections_and_radio(portal):
    await open_form(portal)
    p = portal.page

    assert (await portal.fill(fill("Full name of applicant (English)", "text", "John Perera"))).status == "filled"
    assert await p.input_value("#full") == "John Perera"

    r = await portal.fill(fill("Name with initials (English)", "title_text", ("Mr", "J. Perera")))
    assert r.status == "filled"
    assert await p.input_value("#initials") == "J. Perera"
    assert await p.eval_on_selector("#title", "e => e.value") == "MR."

    assert (await portal.fill(fill("Gender", "dropdown", "Male"))).status == "filled"
    assert await p.eval_on_selector("#gender", "e => e.value") == "MALE"

    # Same label in two boxes: the section decides which one.
    await portal.fill(fill("Address (English)", "text", "12 Galle Road, Colombo 03", "PERMANENT ADDRESS"))
    assert await p.input_value("#perm") == "12 Galle Road, Colombo 03"
    assert await p.input_value("#res") == ""

    assert (await portal.fill(fill("BOI registered", "radio", "No"))).status == "filled"
    assert await p.is_checked("#boiN") and not await p.is_checked("#boiY")


async def test_never_guesses_or_hides_problems(portal):
    await open_form(portal)
    p = portal.page

    no_match = await portal.fill(fill("Country of birth", "dropdown", "Sri Lnka"))  # typo: no exact option
    assert no_match.status == "no_match"
    assert await p.eval_on_selector("#country", "e => e.value") == ""

    ambiguous = await portal.fill(fill("Address (English)", "text", "x" * 12))
    assert ambiguous.status == "not_found" and "add a section" in ambiguous.detail

    cut = await portal.fill(fill("Address (English)", "text", "45 Temple Road, Kandy", "RESIDENTIAL ADDRESS"))
    assert cut.status == "mismatch"  # the box only takes 12 characters

    assert (await portal.fill(fill("Date of birth", "date", None))).status == "missing"
    assert (await portal.fill(fill("Website URL", "text", "x"))).status == "not_found"


async def test_upload_and_buttons_untouched(portal, tmp_path):
    await open_form(portal)
    p = portal.page
    nic = tmp_path / "nic.jpg"
    nic.write_bytes(b"fake")

    # "Document Type" is also a table header; the row with the dropdowns is used.
    r = await portal.upload(Upload("nic_front", "NIC (front)", ("NIC", "NATIONAL IDENTITY CARD")), nic)
    assert r.status == "filled", r.detail
    assert await p.eval_on_selector("#TPR001B1_0_docsubtype", "e => e.value") == "NATIONAL IDENTITY CARD"
    assert "nic.jpg" in await p.inner_text("#TPR001B1_0_tbl")

    await portal.fill(fill("Purpose of registration", "dropdown", "Tax purpose"))
    assert await p.evaluate("() => [window.saved, window.submitted]") == [None, None]


async def test_known_element_ids_come_first(portal):
    await open_form(portal)
    by_id = FieldFill("Label that is not on the page", "text", "By Id", "test", ids=("full",))
    assert (await portal.fill(by_id)).status == "filled"
    assert await portal.page.input_value("#full") == "By Id"

    radio = FieldFill("Civil status", "radio", "No", "test", ids=("boiY", "boiN"))
    assert (await portal.fill(radio)).status == "filled"
    assert await portal.page.is_checked("#boiN")

    # An id that is not on the page falls back to the label.
    fallback = FieldFill("Gender", "dropdown", "Female", "test", ids=("no-such-id",))
    assert (await portal.fill(fallback)).status == "filled"


async def test_learn_reads_hidden_controls_without_typing(portal):
    from app.ird.learn import learn_form

    # Before the CAPTCHA step the details are hidden, so they must still be listed.
    await portal.page.goto(FORM.as_uri())
    knowledge = await learn_form(portal, "INDIVIDUAL LOCAL")
    by_id = {c["id"]: c for c in knowledge["controls"]}
    assert by_id["full"]["visible"] is False and "Full name" in by_id["full"]["label"]
    assert by_id["gender"]["options"] == ["", "MALE", "FEMALE"]
    assert by_id["res"]["maxlength"] == 12
    assert any(b["id"] == "submitBtn" for b in knowledge["buttons"])
    assert knowledge["file_inputs"] == []  # created only when Select Files is pressed
    assert await portal.page.input_value("#full") == ""


async def test_type_is_chosen_again_after_a_wrong_captcha(portal):
    import asyncio

    await portal.open_registration("INDIVIDUAL LOCAL", url=FORM.as_uri())
    messages = []
    portal.say = messages.append
    waiting = asyncio.create_task(portal.wait_for_form(timeout_s=10))
    # The IRD page reloads after a wrong CAPTCHA with the type cleared.
    await portal.page.eval_on_selector("#EntityCode", "e => { e.value = ''; }")
    await asyncio.sleep(1.5)
    assert await portal.page.eval_on_selector("#EntityCode", "e => e.value") == "1"
    assert "chosen again" in messages[0]
    await portal.page.click("#captchaNext")  # the person retypes the CAPTCHA
    await waiting


async def test_form_for_the_wrong_type_is_refused(portal):
    import pytest as _pytest

    from app.ird.portal import PortalError

    await portal.open_registration("INDIVIDUAL LOCAL", url=FORM.as_uri())
    await portal.page.select_option("#EntityCode", "3")  # REGISTERED COMPANY
    await portal.page.click("#captchaNext")
    with _pytest.raises(PortalError, match="not \"INDIVIDUAL LOCAL\""):
        await portal.wait_for_form(timeout_s=5)
