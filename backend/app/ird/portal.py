"""Drives the IRD registration form in a visible Chrome window.

Safety rules, enforced by how this module is written:

- It presses one kind of button only: "Select Files" in a document row, which
  opens the file picker and adds the file to the page. Otherwise it only types
  into text boxes, sets dropdowns and type-ahead boxes through the page's own
  widget API, and ticks Yes/No options. Every other button, including Next
  after the CAPTCHA, Add Business/Director, Save and Submit, is pressed by a
  person.
- It never reads, solves or fills the CAPTCHA. It waits until a person has
  passed it.
- A dropdown is only set when one option matches the value exactly (ignoring
  case, spaces and punctuation). Otherwise it is left for staff.
- After typing, the value is read back; any difference is reported.
"""

import asyncio
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Protocol

from app.ird.plan import SUPPORTING_DOCUMENT, FieldFill, Upload

REGISTRATION_URL = "https://eservices.ird.gov.lk/Registration/TINRegistration/ShowRequestHeader"
TYPE_ID = "EntityCode"  # the Registration type dropdown
# The only buttons ever pressed: "Select Files" in a document row, e.g. TPR001B1_0_btn.
SELECT_FILES_ID = re.compile(r"^TPR\w+_\d+_btn$")

# Text of the chosen registration type ("" when none), or null if the dropdown is not on the page.
SELECTED_TYPE_JS = """
(id) => {
  const el = document.getElementById(id);
  if (!el) return null;
  const w = window.jQuery && jQuery(el).data('kendoDropDownList');
  if (w) return w.value() ? w.text() : '';
  if (el.tagName === 'SELECT') return el.value ? el.options[el.selectedIndex].text : '';
  return null;
}
"""


def _same_text(shown: str, wanted: str) -> bool:
    """The IRD page upper-cases some boxes; spacing and case do not count as a difference."""
    return " ".join(shown.split()).casefold() == " ".join(wanted.split()).casefold()


def _norm(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())
# Shown on the form for every registration type once the CAPTCHA is passed.
FORM_READY_LABEL = "Purpose of registration"
CAPTCHA_WAIT_SECONDS = 15 * 60

Status = Literal["filled", "missing", "not_found", "no_match", "mismatch", "error"]


@dataclass
class FillResult:
    label: str
    section: str | None
    status: Status
    value: str | None = None
    detail: str = ""


class PortalError(Exception):
    pass


class Portal(Protocol):
    async def open_registration(self, registration_type: str) -> FillResult: ...
    async def wait_for_form(self, timeout_s: float = CAPTCHA_WAIT_SECONDS) -> None: ...
    async def fill(self, item: FieldFill) -> FillResult: ...
    async def upload(self, item: Upload, path: Path) -> FillResult: ...
    async def form_present(self) -> str | None:
        """None while the registration form is on screen; otherwise what the page
        shows instead (e.g. the IRD's "Exception details" error page)."""
        try:
            if isinstance(await self._controls(None, FORM_READY_LABEL), list):
                return None
            text = await self.page.evaluate("() => document.body.innerText.replace(/\\s+/g, ' ').slice(0, 300)")
        except Exception as err:
            text = str(err).splitlines()[0]
        return text or "an empty page"

    async def page_messages(self) -> list[str]:
        """Messages the page is showing: pop-up dialogs and validation errors."""
        return await self.page.evaluate("""() => [...document.querySelectorAll(
            '.k-window, .alert, .validation-summary-errors, .field-validation-error, .k-invalid-msg, [role=alert]')]
            .filter(e => e.offsetWidth || e.offsetHeight)
            .map(e => e.innerText.trim().replace(/\\s+/g, ' ')).filter(Boolean).slice(0, 20)""")

    async def describe_form(self) -> list[dict]: ...
    async def form_present(self) -> str | None: ...
    async def form_present(self) -> str | None:
        """None while the registration form is on screen; otherwise what the page
        shows instead (e.g. the IRD's "Exception details" error page)."""
        try:
            if isinstance(await self._controls(None, FORM_READY_LABEL), list):
                return None
            text = await self.page.evaluate("() => document.body.innerText.replace(/\\s+/g, ' ').slice(0, 300)")
        except Exception as err:
            text = str(err).splitlines()[0]
        return text or "an empty page"

    async def page_messages(self) -> list[str]: ...
    async def screenshot(self) -> bytes: ...
    async def wait_until_closed(self) -> None: ...
    async def close(self) -> None: ...


# Runs in the page. Finds the controls that belong to a label, optionally
# inside the box whose heading is `section`, and tags them for Playwright.
FIND_CONTROLS_JS = """
({section, label, tag}) => {
  const norm = s => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  // Deepest visible elements whose whole text is the label ("* " and spacing ignored).
  const matches = (root, text) => {
    const hits = [...root.querySelectorAll('label, td, th, span, div, legend, b, strong, p, h1, h2, h3, h4')]
      .filter(e => visible(e) && !e.querySelector('input,select,textarea') && norm(e.textContent) === norm(text));
    return hits.filter(e => !hits.some(o => o !== e && e.contains(o)));
  };

  const controlsFor = lab => {
    let controls = [];
    const forId = lab.getAttribute && lab.getAttribute('for');
    if (forId && document.getElementById(forId)) controls = [document.getElementById(forId)];
    if (!controls.length) {
      // Controls in the same table row; outside tables, the nearest small container that has some.
      let box = lab.closest('tr');
      if (!box) {
        box = lab.parentElement;
        for (let i = 0; i < 3 && box && !box.querySelector('input,select,textarea'); i++) box = box.parentElement;
      }
      if (!box) return [];
      // Only controls after the label, so the previous field in the row is not used.
      controls = [...box.querySelectorAll('input,select,textarea')]
        .filter(c => lab.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING);
    }
    return controls.filter(c => c.type !== 'hidden' || c.dataset.role)
                   .filter(c => visible(c) || c.dataset.role || visible(c.closest('.k-widget')));
  };

  // Labels that have an input next to them (a table header with the same text does not).
  let labels = matches(document.body, label).map(lab => ({lab, controls: controlsFor(lab)}))
                                            .filter(x => x.controls.length);
  if (!labels.length) return {error: 'label not found'};
  if (section) {
    // The first such label after the section heading (e.g. PERMANENT ADDRESS).
    const heads = matches(document.body, section);
    if (!heads.length) return {error: 'section "' + section + '" not found'};
    labels = labels.filter(x => heads[0].compareDocumentPosition(x.lab) & Node.DOCUMENT_POSITION_FOLLOWING).slice(0, 1);
    if (!labels.length) return {error: 'label not found after "' + section + '"'};
  }
  if (labels.length > 1) return {error: 'label appears ' + labels.length + ' times; add a section'};
  let controls = labels[0].controls;
  if (!controls.length) return {error: 'no usable input next to the label'};
  return controls.map((c, i) => {
    const id = tag + '-' + i;
    c.setAttribute('data-tin-target', id);
    return {id, elementId: c.id || '', tag: c.tagName.toLowerCase(), type: c.type || '', role: c.dataset.role || '',
            name: c.name || '', radioLabel: c.type === 'radio'
              ? (document.querySelector('label[for="' + c.id + '"]')?.textContent
                 || c.nextSibling?.textContent || c.parentElement?.textContent || '').trim() : ''};
  });
}
"""

# Same result shape as FIND_CONTROLS_JS, for controls known by element id.
FIND_BY_IDS_JS = """
({ids, tag}) => ids.map(id => document.getElementById(id)).filter(Boolean).map((c, i) => {
  const t = tag + '-' + i;
  c.setAttribute('data-tin-target', t);
  return {id: t, elementId: c.id || '', tag: c.tagName.toLowerCase(), type: c.type || '', role: c.dataset.role || '',
          name: c.name || '', radioLabel: c.type === 'radio'
            ? (document.querySelector('label[for="' + c.id + '"]')?.textContent
               || c.nextSibling?.textContent || c.parentElement?.textContent || '').trim() : ''};
})
"""

# Sets a Kendo dropdown or a plain <select> to the option whose text matches
# exactly after normalising. Returns what happened, never picks a near match.
SET_DROPDOWN_JS = """
({target, value}) => {
  const norm = s => (s || '').toString().toLowerCase().replace(/[^a-z0-9]/g, '');
  const el = document.querySelector('[data-tin-target="' + target + '"]');
  if (!el) return {status: 'error', detail: 'control vanished'};
  const $ = window.jQuery;
  const widget = $ && $(el).data('kendoDropDownList') || $ && $(el).data('kendoComboBox');
  if (widget) {
    const textField = widget.options.dataTextField, valueField = widget.options.dataValueField;
    const items = widget.dataSource.data().toJSON();
    const hits = items.filter(it => norm(textField ? it[textField] : it) === norm(value));
    if (hits.length !== 1) return {status: 'no_match', detail: items.length + ' options, ' + hits.length + ' exact matches'};
    widget.value(valueField ? hits[0][valueField] : hits[0]);
    // As a person's choice does: the widget's change event and the input's own
    // change event (pages hang behaviour on both, e.g. enabling "If others").
    widget.trigger('change');
    $(el).trigger('change');
    return {status: 'filled', value: textField ? hits[0][textField] : hits[0]};
  }
  if (el.tagName === 'SELECT') {
    const hits = [...el.options].filter(o => norm(o.text) === norm(value));
    if (hits.length !== 1) return {status: 'no_match', detail: el.options.length + ' options, ' + hits.length + ' exact matches'};
    el.value = hits[0].value;
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return {status: 'filled', value: hits[0].text};
  }
  return {status: 'error', detail: 'not a dropdown'};
}
"""

# Chooses an entry in a Kendo type-ahead box the way a person would: search,
# then pick the one suggestion whose text matches exactly, so the page's own
# "select" handler runs (it fills the hidden activity code). Never a near match.
SET_AUTOCOMPLETE_JS = """
async ({target, value}) => {
  const norm = s => (s || '').toString().toLowerCase().replace(/[^a-z0-9]/g, '');
  const el = document.querySelector('[data-tin-target="' + target + '"]');
  const $ = window.jQuery;
  const w = el && $ && $(el).data('kendoAutoComplete');
  if (!w) return {status: 'error', detail: 'not a type-ahead box'};
  const tf = w.options.dataTextField;
  const text = it => (tf ? it[tf] : it);
  try { await w.dataSource.read(); } catch (e) {}
  const hits = w.dataSource.data().toJSON().filter(it => norm(text(it)) === norm(value));
  if (hits.length !== 1) return {status: 'no_match', detail: w.dataSource.total() + ' options, ' + hits.length + ' exact matches'};
  w.search(text(hits[0]));
  await new Promise(r => setTimeout(r, 400));
  const items = [...w.items()];
  const idx = items.findIndex((li, i) => norm(text(w.dataItem(i))) === norm(value));
  if (idx < 0) return {status: 'no_match', detail: 'not among the suggestions'};
  w.value(text(hits[0]));
  w.trigger('select', {item: $(items[idx])});
  w.trigger('change');
  $(el).trigger('change');
  w.close();
  return {status: 'filled', value: text(hits[0])};
}
"""

# Sets a Kendo date picker from yyyy-MM-dd and reads the widget's value back.
SET_DATE_JS = """
({target, value}) => {
  const el = document.querySelector('[data-tin-target="' + target + '"]');
  const w = el && window.jQuery && jQuery(el).data('kendoDatePicker');
  if (!w) return {status: 'error', detail: 'not a date picker'};
  const [y, m, d] = value.split('-').map(Number);
  w.value(new Date(y, m - 1, d));
  w.trigger('change');
  jQuery(el).trigger('change');
  const v = w.value();
  if (!v) return {status: 'mismatch', detail: 'the date picker did not accept ' + value};
  const shown = kendo.toString(v, 'yyyy-MM-dd');
  return shown === value ? {status: 'filled', value: shown}
                         : {status: 'mismatch', value: shown, detail: 'date picker shows ' + shown};
}
"""

# Lists every visible label with its controls and, for dropdowns, the options.
DESCRIBE_JS = """
() => {
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const $ = window.jQuery;
  const out = [];
  for (const row of document.querySelectorAll('tr, .form-group, .row')) {
    if (!visible(row)) continue;
    const label = [...row.querySelectorAll('label, td, th, span')]
      .find(e => visible(e) && e.textContent.trim() && !e.querySelector('input,select,textarea'));
    const controls = [...row.querySelectorAll('input,select,textarea')]
      .filter(c => c.type !== 'hidden' || c.dataset.role);
    if (!label || !controls.length) continue;
    out.push({
      label: label.textContent.trim().replace(/\\s+/g, ' '),
      controls: controls.map(c => {
        const w = $ && ($(c).data('kendoDropDownList') || $(c).data('kendoComboBox'));
        const f = w && w.options.dataTextField;
        return {id: c.id, name: c.name, type: c.type, role: c.dataset.role || '',
                options: w ? w.dataSource.data().toJSON().map(it => f ? it[f] : it)
                        : c.tagName === 'SELECT' ? [...c.options].map(o => o.text) : undefined};
      }),
    });
  }
  return out;
}
"""


class PlaywrightPortal:
    """The real portal in a visible Chrome window (uses the installed Google Chrome)."""

    def __init__(self, page, browser, playwright, settle_ms: int = 800):
        self.page = page
        self._browser = browser
        self._playwright = playwright
        self._n = 0
        self.settle_ms = settle_ms
        self.registration_type: str | None = None
        self.say = print  # messages for the person at the computer

    @classmethod
    async def launch(cls, headless: bool = False) -> "PlaywrightPortal":
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        browser = await pw.chromium.launch(channel="chrome", headless=headless)
        page = await (await browser.new_context(viewport={"width": 1366, "height": 900})).new_page()
        page.set_default_timeout(8000)  # a missing element is reported quickly instead of hanging
        return cls(page, browser, pw)

    # ----- steps -----

    async def open_registration(self, registration_type: str, url: str = REGISTRATION_URL) -> FillResult:
        await self.page.goto(url, wait_until="networkidle")
        self.registration_type = registration_type
        return await self._choose_type()

    async def _choose_type(self) -> FillResult:
        assert self.registration_type is not None
        return await self.fill(FieldFill("Registration type", "dropdown", self.registration_type,
                                         "registration type", ids=(TYPE_ID,)))

    async def _selected_type(self) -> str | None:
        return await self.page.evaluate(SELECTED_TYPE_JS, TYPE_ID)

    async def wait_for_form(self, timeout_s: float = CAPTCHA_WAIT_SECONDS) -> None:
        """Wait while a person types the CAPTCHA and clicks Next.

        A wrong CAPTCHA reloads the first screen with the registration type
        cleared; it is chosen again so the person only has to retype the
        CAPTCHA. Once the form opens, the registration type is checked, so a
        form for the wrong type is never filled in.
        """
        deadline = asyncio.get_running_loop().time() + timeout_s
        while asyncio.get_running_loop().time() < deadline:
            if self.page.is_closed():
                raise PortalError("The browser was closed before the form opened.")
            try:
                ready = isinstance(await self._controls(None, FORM_READY_LABEL), list)
                selected = await self._selected_type()
            except Exception:  # the page is navigating (CAPTCHA submitted); look again shortly
                await asyncio.sleep(1)
                continue
            wrong = bool(self.registration_type) and selected is not None and _norm(selected) != _norm(self.registration_type or "")
            if ready:
                if wrong:
                    raise PortalError(
                        f'The form opened for "{selected}", not "{self.registration_type}". Nothing was filled in.'
                    )
                await self._settle()
                return
            if wrong:
                # Back on the first screen with the type cleared or changed, e.g. after a wrong CAPTCHA.
                again = await self._choose_type()
                if again.status == "filled":
                    self.say(f"The registration type was reset, so {self.registration_type} was chosen again. "
                             "Type the new CAPTCHA and click Next.")
            await asyncio.sleep(1)
        raise PortalError("Timed out waiting for the CAPTCHA to be completed.")

    async def fill(self, item: FieldFill) -> FillResult:
        base = FillResult(item.label, item.section, "missing")
        if item.value in (None, "") or (item.kind == "title_text" and not item.value[1]):
            return base
        found: list[dict] | dict = []
        if item.ids:  # known element ids from the live form; the label is the fallback
            self._n += 1
            found = await self.page.evaluate(FIND_BY_IDS_JS, {"ids": list(item.ids), "tag": f"t{self._n}"})
        if not found:
            found = await self._controls(item.section, item.label)
        if isinstance(found, dict):
            return FillResult(item.label, item.section, "not_found", detail=found.get("error", ""))
        try:
            match item.kind:
                case "text":
                    return await self._type(item, self._first(found, text=True), str(item.value))
                case "date":
                    return await self._date(item, found, str(item.value))
                case "dropdown":
                    return await self._dropdown(item, self._first(found, dropdown=True), str(item.value))
                case "radio":
                    return await self._radio(item, found, str(item.value))
                case "autocomplete":
                    return await self._autocomplete(item, found, str(item.value))
                case "title_text":
                    title, text = item.value
                    result = await self._type(item, self._first(found, text=True), text)
                    if title and (dd := self._first(found, dropdown=True)):
                        t = await self._dropdown(item, dd, title)
                        if t.status != "filled":
                            result.detail = f"title not set: {t.detail}".strip()
                            result.status = "no_match"
                    return result
        except Exception as err:  # one field going wrong must not stop the rest; it is reported
            return FillResult(item.label, item.section, "error", detail=str(err).splitlines()[0][:200])

    async def upload(self, item: Upload, path: Path) -> FillResult:
        """Choose the document type and sub-type, then attach the file with the
        row's own "Select Files" button. This is the only button this module
        presses: it opens the file picker and adds the file to the page; the IRD
        receives it only when a person presses Next/Save and Submit."""
        section = "Supporting Documents"
        found = await self._controls(None, "Document Type")
        if isinstance(found, dict):
            return FillResult(item.label, section, "not_found", detail=f"Document Type: {found.get('error')}")
        dropdowns = [c for c in found if c["tag"] == "select" or c["role"] in ("dropdownlist", "combobox")]
        button = next((c for c in found if SELECT_FILES_ID.match(c["elementId"])), None)
        if len(dropdowns) < 2 or button is None:
            return FillResult(item.label, section, "not_found", detail="document type, sub-type or Select Files missing")

        doc_type = await self._dropdown(FieldFill("Document Type", "dropdown", SUPPORTING_DOCUMENT, "doc"),
                                        dropdowns[0], SUPPORTING_DOCUMENT)
        if doc_type.status != "filled":
            return FillResult(item.label, section, doc_type.status, detail=f"Document Type: {doc_type.detail}")
        sub = None
        for option in item.sub_types:
            sub = await self._dropdown(FieldFill("Sub Document Type", "dropdown", option, "doc"), dropdowns[1], option)
            if sub.status == "filled":
                break
        if sub is None or sub.status != "filled":
            return FillResult(item.label, section, "no_match",
                              detail=f"no sub document type among {', '.join(item.sub_types)}")

        table = "#" + button["elementId"].removesuffix("_btn") + "_tbl"
        rows_before = await self.page.locator(f"{table} tr").count()
        try:
            async with self.page.expect_file_chooser(timeout=5000) as chooser:
                await self.page.locator(f'[data-tin-target="{button["id"]}"]').click()
            await (await chooser.value).set_files(str(path))
        except Exception as err:
            return FillResult(item.label, section, "error", detail=f"file picker did not open: {err}")
        await self._settle()
        if await self.page.locator(f"{table} tr").count() <= rows_before:
            return FillResult(item.label, section, "error", detail="the file was not added; check the page for a message")
        return FillResult(item.label, section, "filled", value=f"{sub.value}: {path.name}")

    async def form_present(self) -> str | None:
        """None while the registration form is on screen; otherwise what the page
        shows instead (e.g. the IRD's "Exception details" error page)."""
        try:
            if isinstance(await self._controls(None, FORM_READY_LABEL), list):
                return None
            text = await self.page.evaluate("() => document.body.innerText.replace(/\\s+/g, ' ').slice(0, 300)")
        except Exception as err:
            text = str(err).splitlines()[0]
        return text or "an empty page"

    async def page_messages(self) -> list[str]:
        """Messages the page is showing: pop-up dialogs and validation errors."""
        return await self.page.evaluate("""() => [...document.querySelectorAll(
            '.k-window, .alert, .validation-summary-errors, .field-validation-error, .k-invalid-msg, [role=alert]')]
            .filter(e => e.offsetWidth || e.offsetHeight)
            .map(e => e.innerText.trim().replace(/\\s+/g, ' ')).filter(Boolean).slice(0, 20)""")

    async def describe_form(self) -> list[dict]:
        return await self.page.evaluate(DESCRIBE_JS)

    async def screenshot(self) -> bytes:
        return await self.page.screenshot(full_page=True)

    async def wait_until_closed(self) -> None:
        while not self.page.is_closed() and self._browser.is_connected():
            await asyncio.sleep(1)

    async def close(self) -> None:
        try:
            await self._browser.close()
        finally:
            await self._playwright.stop()

    # ----- helpers -----

    async def _controls(self, section: str | None, label: str) -> list[dict] | dict:
        self._n += 1
        return await self.page.evaluate(FIND_CONTROLS_JS, {"section": section, "label": label, "tag": f"t{self._n}"})

    @staticmethod
    def _first(found: list[dict], *, text: bool = False, dropdown: bool = False) -> dict | None:
        for c in found:
            is_dropdown = c["tag"] == "select" or c["role"] in ("dropdownlist", "combobox")
            if dropdown and is_dropdown:
                return c
            if text and not is_dropdown and c["type"] not in ("radio", "checkbox", "file", "hidden"):
                return c
        return None

    async def _type(self, item: FieldFill, control: dict | None, value: str) -> FillResult:
        if control is None:
            return FillResult(item.label, item.section, "not_found", detail="no text box next to the label")
        box = self._locate(control)
        await box.fill(value)
        await box.press("Tab")  # lets date pickers and validators react
        await self._settle()
        # Read back by element id: some boxes are re-drawn by the page after a change.
        typed = await self._locate(control).input_value()
        if _same_text(typed, value):
            return FillResult(item.label, item.section, "filled", value)
        return FillResult(item.label, item.section, "mismatch", value, f'form shows "{typed}"')

    def _locate(self, control: dict):
        if control.get("elementId"):
            return self.page.locator(f'[id="{control["elementId"]}"]')
        return self.page.locator(f'[data-tin-target="{control["id"]}"]')

    async def _date(self, item: FieldFill, found: list[dict], value: str) -> FillResult:
        """Kendo date pickers are set through their own API with a real date and
        read back from the widget, so a wrongly formatted date can never be sent."""
        picker = next((c for c in found if c["role"] == "datepicker"), None)
        if picker is None:  # a plain text box: type it like any other value
            return await self._type(item, self._first(found, text=True), value)
        result = await self.page.evaluate(SET_DATE_JS, {"target": picker["id"], "value": value})
        await self._settle()
        return FillResult(item.label, item.section, result["status"], result.get("value") or value,
                          result.get("detail", ""))

    async def _dropdown(self, item: FieldFill, control: dict | None, value: str) -> FillResult:
        if control is None:
            return FillResult(item.label, item.section, "not_found", detail="no dropdown next to the label")
        result = await self.page.evaluate(SET_DROPDOWN_JS, {"target": control["id"], "value": value})
        await self._settle()  # dependent lists (district → DS → GN) load after a change
        return FillResult(item.label, item.section, result["status"], result.get("value") or value,
                          result.get("detail", ""))

    async def _autocomplete(self, item: FieldFill, found: list[dict], value: str) -> FillResult:
        box = next((c for c in found if c["role"] == "autocomplete"), None)
        if box is None:
            return FillResult(item.label, item.section, "not_found", detail="no type-ahead box")
        result = await self.page.evaluate(SET_AUTOCOMPLETE_JS, {"target": box["id"], "value": value})
        await self._settle()
        out = FillResult(item.label, item.section, result["status"], result.get("value") or value, result.get("detail", ""))
        code_box = next((c for c in found if c is not box and c["role"] != "autocomplete"), None)
        if out.status == "filled" and code_box is not None:  # the page fills the 6-digit activity code
            code = await self.page.locator(f'[data-tin-target="{code_box["id"]}"]').input_value()
            if code.strip() != value[:6]:
                out.status, out.detail = "mismatch", f'activity code box shows "{code}"'
        return out

    async def _radio(self, item: FieldFill, found: list[dict], value: str) -> FillResult:
        norm = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())  # noqa: E731
        radios = [c for c in found if c["type"] == "radio" and norm(c["radioLabel"]) == norm(value)]
        if len(radios) != 1:
            return FillResult(item.label, item.section, "no_match", value, f"{len(radios)} options called {value}")
        radio = self._locate(radios[0])
        await radio.click()  # a person's click; the page may answer with its own message
        await self._settle()
        if not await radio.is_checked():
            return FillResult(item.label, item.section, "no_match", value,
                              "the page did not accept it (it may be showing a message); please choose it yourself")
        return FillResult(item.label, item.section, "filled", value)

    async def _settle(self) -> None:
        try:
            await self.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        await self.page.wait_for_timeout(self.settle_ms)


def results_json(results: list[FillResult]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2)
