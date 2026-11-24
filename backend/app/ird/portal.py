"""Drives the IRD registration form in a visible Chrome window.

Safety rules, enforced by how this module is written:

- It never presses a button or link. It only types into text boxes, sets
  dropdowns through the page's own widget API, ticks Yes/No radio options and
  attaches files. Every button, including Next after the CAPTCHA, Add
  Business/Director, Save and Submit, is pressed by a person.
- It never reads, solves or fills the CAPTCHA. It waits until a person has
  passed it.
- A dropdown is only set when one option matches the value exactly (ignoring
  case, spaces and punctuation). Otherwise it is left for staff.
- After typing, the value is read back; any difference is reported.
"""

import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Protocol

from app.ird.plan import SUPPORTING_DOCUMENT, FieldFill, Upload

REGISTRATION_URL = "https://eservices.ird.gov.lk/Registration/TINRegistration/ShowRequestHeader"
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
    async def describe_form(self) -> list[dict]: ...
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
    return {id, tag: c.tagName.toLowerCase(), type: c.type || '', role: c.dataset.role || '',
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
  return {id: t, tag: c.tagName.toLowerCase(), type: c.type || '', role: c.dataset.role || '',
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
    widget.trigger('change');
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

    @classmethod
    async def launch(cls, headless: bool = False) -> "PlaywrightPortal":
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        browser = await pw.chromium.launch(channel="chrome", headless=headless)
        page = await (await browser.new_context(viewport={"width": 1366, "height": 900})).new_page()
        return cls(page, browser, pw)

    # ----- steps -----

    async def open_registration(self, registration_type: str, url: str = REGISTRATION_URL) -> FillResult:
        await self.page.goto(url, wait_until="networkidle")
        result = await self.fill(FieldFill("Registration type", "dropdown", registration_type, "registration type"))
        return result

    async def wait_for_form(self, timeout_s: float = CAPTCHA_WAIT_SECONDS) -> None:
        """Wait while a person types the CAPTCHA and clicks Next."""
        deadline = asyncio.get_running_loop().time() + timeout_s
        while asyncio.get_running_loop().time() < deadline:
            if self.page.is_closed():
                raise PortalError("The browser was closed before the form opened.")
            found = await self._controls(None, FORM_READY_LABEL)
            if isinstance(found, list):
                await self._settle()
                return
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
                case "text" | "date":
                    return await self._type(item, self._first(found, text=True), str(item.value))
                case "dropdown":
                    return await self._dropdown(item, self._first(found, dropdown=True), str(item.value))
                case "radio":
                    return await self._radio(item, found, str(item.value))
                case "title_text":
                    title, text = item.value
                    result = await self._type(item, self._first(found, text=True), text)
                    if title and (dd := self._first(found, dropdown=True)):
                        t = await self._dropdown(item, dd, title)
                        if t.status != "filled":
                            result.detail = f"title not set: {t.detail}".strip()
                            result.status = "no_match"
                    return result
        except PortalError as err:
            return FillResult(item.label, item.section, "error", detail=str(err))

    async def upload(self, item: Upload, path: Path) -> FillResult:
        doc_type = await self.fill(FieldFill("Document Type", "dropdown", SUPPORTING_DOCUMENT, "document type"))
        if doc_type.status != "filled":
            return FillResult(item.label, "Supporting Documents", doc_type.status, detail=f"Document Type: {doc_type.detail}")
        sub = None
        for option in item.sub_types:
            sub = await self.fill(FieldFill("Sub Document Type", "dropdown", option, "sub document type"))
            if sub.status == "filled":
                break
        if sub is None or sub.status != "filled":
            return FillResult(item.label, "Supporting Documents", "no_match",
                              detail=f"no sub document type among {', '.join(item.sub_types)}")
        file_input = self.page.locator("#uploaddiv input[type=file], input[type=file]").first
        if await file_input.count() == 0:
            return FillResult(item.label, "Supporting Documents", "not_found", detail="no file input")
        await file_input.set_input_files(str(path))
        await self._settle()
        return FillResult(item.label, "Supporting Documents", "filled", value=f"{sub.value}: {path.name}")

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
        box = self.page.locator(f'[data-tin-target="{control["id"]}"]')
        await box.fill(value)
        await box.press("Tab")  # lets date pickers and validators react
        await self._settle()
        typed = await box.input_value()
        if typed.strip() != value.strip():
            return FillResult(item.label, item.section, "mismatch", value, f'form shows "{typed}"')
        return FillResult(item.label, item.section, "filled", value)

    async def _dropdown(self, item: FieldFill, control: dict | None, value: str) -> FillResult:
        if control is None:
            return FillResult(item.label, item.section, "not_found", detail="no dropdown next to the label")
        result = await self.page.evaluate(SET_DROPDOWN_JS, {"target": control["id"], "value": value})
        await self._settle()  # dependent lists (district → DS → GN) load after a change
        return FillResult(item.label, item.section, result["status"], result.get("value") or value,
                          result.get("detail", ""))

    async def _radio(self, item: FieldFill, found: list[dict], value: str) -> FillResult:
        norm = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())  # noqa: E731
        radios = [c for c in found if c["type"] == "radio" and norm(c["radioLabel"]) == norm(value)]
        if len(radios) != 1:
            return FillResult(item.label, item.section, "no_match", value, f"{len(radios)} options called {value}")
        await self.page.locator(f'[data-tin-target="{radios[0]["id"]}"]').check()
        await self._settle()
        return FillResult(item.label, item.section, "filled", value)

    async def _settle(self) -> None:
        try:
            await self.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        await self.page.wait_for_timeout(self.settle_ms)


def results_json(results: list[FillResult]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2)
