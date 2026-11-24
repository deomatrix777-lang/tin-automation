"""Learn how the IRD registration form works, without filling it in.

After a person passes the CAPTCHA, this reads:

1. Every input, dropdown and text area on the page, including hidden ones
   (pop-ups such as Add Business / Add Director are often already in the page),
   with the nearest label text, so the plan can use exact element ids.
2. Every button and file input, to see how uploads and pop-ups work.
3. Fields that only appear after a Yes answer (BOI, dual citizenship, civil
   status, parent company): the radio is ticked in the browser, the new fields
   are read, and the original answer is put back.
4. The IRD's own place lists: provinces → districts → divisional secretariats
   → Grama Niladhari divisions, by choosing each one in the browser and reading
   the list it loads. This is the same data the form shows to anyone filling it
   in; requests are spaced out so the IRD site is not loaded heavily.

Nothing is typed into a text box, no button is pressed and nothing is saved.
The browser is closed at the end, which discards the page.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

from app.ird.portal import PlaywrightPortal

# Every control on the page, visible or not, with the nearest label text.
ALL_CONTROLS_JS = """
() => {
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const labelFor = c => {
    if (c.id) { const l = document.querySelector('label[for="' + c.id + '"]'); if (l) return l.textContent; }
    const row = c.closest('tr');
    if (row) { const l = [...row.querySelectorAll('label, td')].find(e => !e.querySelector('input,select,textarea') && e.textContent.trim()); if (l) return l.textContent; }
    const box = c.closest('.form-group, div');
    const l = box && box.querySelector('label');
    return l ? l.textContent : '';
  };
  const $ = window.jQuery;
  return [...document.querySelectorAll('input, select, textarea')]
    .filter(c => c.type !== 'hidden' || c.dataset.role)
    .map(c => {
      const w = $ && ($(c).data('kendoDropDownList') || $(c).data('kendoComboBox'));
      const ac = $ && $(c).data('kendoAutoComplete');
      const f = w && w.options.dataTextField;
      const container = c.closest('[id]');
      return {
        id: c.id, name: c.name, type: c.type, role: c.dataset.role || '',
        label: (labelFor(c) || '').trim().replace(/\\s+/g, ' ').slice(0, 120),
        visible: visible(c) || visible(c.closest('.k-widget')),
        container: container ? container.id : '',
        maxlength: c.maxLength > 0 ? c.maxLength : null,
        options: w ? w.dataSource.data().toJSON().map(it => f ? it[f] : it) : (c.tagName === 'SELECT' ? [...c.options].map(o => o.text) : undefined),
        cascadeFrom: w ? (w.options.cascadeFrom || '') : undefined,
        source: (w || ac) && (w || ac).dataSource.transport && (w || ac).dataSource.transport.options
                  ? JSON.stringify((w || ac).dataSource.transport.options.read || '') : undefined,
        autocomplete: ac ? {minLength: ac.options.minLength, textField: ac.options.dataTextField, filter: ac.options.filter} : undefined,
      };
    });
}
"""

BUTTONS_JS = """
() => [...document.querySelectorAll('button, input[type=button], input[type=submit], a.k-button, .k-upload')]
  .map(b => ({id: b.id, tag: b.tagName.toLowerCase(), text: (b.textContent || b.value || '').trim().slice(0, 60),
              onclick: (b.getAttribute('onclick') || '').slice(0, 200), cls: b.className.slice(0, 80),
              visible: !!(b.offsetWidth || b.offsetHeight)}))
"""

# Tick one radio in the page only (no button, nothing saved) and report it.
TICK_RADIO_JS = """
(id) => { const r = document.getElementById(id); if (!r) return false;
  r.checked = true; r.dispatchEvent(new Event('click', {bubbles: true})); r.dispatchEvent(new Event('change', {bubbles: true}));
  return true; }
"""

# Choose an option in a Kendo dropdown and wait for the dependent list to load.
CASCADE_JS = """
async ({parent, child, value, timeoutMs}) => {
  const $ = window.jQuery;
  const p = $('#' + parent).data('kendoDropDownList'), c = $('#' + child).data('kendoDropDownList');
  if (!p || !c) return {error: 'dropdown missing'};
  const f = p.options.dataTextField, v = p.options.dataValueField;
  const item = p.dataSource.data().toJSON().find(it => (f ? it[f] : it) === value);
  if (!item) return {error: 'no option ' + value};
  const loaded = new Promise(resolve => {
    const done = () => { c.dataSource.unbind('requestEnd', done); setTimeout(resolve, 50); };
    c.dataSource.bind('requestEnd', done);
    setTimeout(resolve, timeoutMs);
  });
  p.value(v ? item[v] : item);
  p.trigger('change');
  await loaded;
  const cf = c.options.dataTextField;
  return {options: c.dataSource.data().toJSON().map(it => cf ? it[cf] : it)};
}
"""

# How buttons, uploads and type-ahead boxes behave: their event handler code
# (read, not run) and the inline scripts that mention uploads.
BEHAVIOUR_JS = """
() => {
  const $ = window.jQuery;
  const src = f => (f && f.toString ? f.toString().slice(0, 3000) : '');
  const handlers = el => {
    const ev = $ && $._data(el, 'events');
    return ev ? Object.fromEntries(Object.entries(ev).map(([k, hs]) => [k, hs.map(h => src(h.handler))])) : null;
  };
  const buttons = {};
  document.querySelectorAll('[id$="_btn"], [id$="Btn"]').forEach(b => { buttons[b.id] = handlers(b); });
  const docEv = $ && $._data(document, 'events');
  const delegated = docEv ? Object.entries(docEv).flatMap(([k, hs]) => hs.filter(h => h.selector)
      .map(h => ({event: k, selector: h.selector, handler: src(h.handler).slice(0, 1500)}))) : [];
  const widgets = {};
  document.querySelectorAll('[data-role]').forEach(el => {
    const w = $ && kendo.widgetInstance($(el));
    if (!w || !w._events) return;
    widgets[el.id] = Object.fromEntries(Object.entries(w._events).map(([k, hs]) => [k, hs.map(src)]));
  });
  const inline = [...document.scripts].filter(s => !s.src && /upload|_btn|file|BusinessActivity|Salutation|director|partner/i.test(s.textContent))
    .map(s => s.textContent.slice(0, 6000));
  return {buttons, delegated, widgets, inline_scripts: inline};
}
"""

# Full lists behind the type-ahead boxes (salutation, business activity): the
# same GET request the box makes while typing, with no filter.
AUTOCOMPLETE_DATA_JS = """
async () => {
  const $ = window.jQuery, out = {};
  for (const el of document.querySelectorAll('[data-role="autocomplete"]')) {
    const w = $(el).data('kendoAutoComplete');
    if (!w) continue;
    try { await w.dataSource.read(); } catch (e) {}
    out[el.id] = {serverFiltering: !!w.dataSource.options.serverFiltering,
                  items: w.dataSource.data().toJSON().slice(0, 5000)};
  }
  return out;
}
"""

REVEAL_RADIOS = {
    "INDIVIDUAL LOCAL": [("DualCitizenship_Y", "DualCitizenship_N"), ("MarriedIN_MARRIED", "MarriedIN_SINGLE")],
    "REGISTERED COMPANY": [("BoiRegisteredIn_Y", "BoiRegisteredIn_N"),
                           ("DoYouHaveaParentCompany_Y", "DoYouHaveaParentCompany_N")],
    "PARTNERSHIP": [("BoiRegisteredIn_Y", "BoiRegisteredIn_N")],
}
CITY = "TaxpayerDetail_AdditionalCityAddressModel_"


async def learn_form(
    portal: PlaywrightPortal,
    registration_type: str,
    *,
    places: bool = False,
    with_gn: bool = False,
    pause_s: float = 0.4,
    say: Callable[[str], None] = print,
) -> dict[str, Any]:
    page = portal.page
    knowledge: dict[str, Any] = {"registration_type": registration_type}
    knowledge["controls"] = await page.evaluate(ALL_CONTROLS_JS)
    knowledge["buttons"] = await page.evaluate(BUTTONS_JS)
    knowledge["file_inputs"] = await page.evaluate(
        "() => [...document.querySelectorAll('input[type=file]')].map(f => ({id: f.id, name: f.name, "
        "multiple: f.multiple, accept: f.accept, visible: !!(f.offsetWidth || f.offsetHeight), "
        "parent: f.parentElement && f.parentElement.className}))"
    )

    # Fields revealed by a Yes answer.
    revealed = {}
    before = {c["id"] for c in knowledge["controls"] if c["visible"]}
    for yes, no in REVEAL_RADIOS.get(registration_type, []):
        if not await page.evaluate(TICK_RADIO_JS, yes):
            continue
        await page.wait_for_timeout(600)
        now = await page.evaluate(ALL_CONTROLS_JS)
        revealed[yes] = [c for c in now if c["visible"] and c["id"] not in before]
        await page.evaluate(TICK_RADIO_JS, no)
        await page.wait_for_timeout(300)
    knowledge["revealed_by_yes"] = revealed
    knowledge["behaviour"] = await page.evaluate(BEHAVIOUR_JS)
    knowledge["autocomplete_data"] = await page.evaluate(AUTOCOMPLETE_DATA_JS)

    if places:
        knowledge["places"] = await _learn_places(page, with_gn, pause_s, say)
    return knowledge


async def _learn_places(page, with_gn: bool, pause_s: float, say: Callable[[str], None]) -> dict[str, Any]:
    async def cascade(parent: str, child: str, value: str) -> list[str]:
        await asyncio.sleep(pause_s)
        result = await page.evaluate(CASCADE_JS, {"parent": CITY + parent, "child": CITY + child,
                                                  "value": value, "timeoutMs": 8000})
        if "error" in result:
            say(f"  could not read {child} for {value}: {result['error']}")
            return []
        return result["options"]

    provinces = await page.evaluate(
        f"() => jQuery('#{CITY}ProvinceCode').data('kendoDropDownList').dataSource.data().toJSON()"
        f".map(it => it[jQuery('#{CITY}ProvinceCode').data('kendoDropDownList').options.dataTextField])"
    )
    tree: dict[str, Any] = {}
    for province in provinces:
        districts = await cascade("ProvinceCode", "DistrictCode", province)
        say(f"{province}: {len(districts)} districts")
        tree[province] = {}
        for district in districts:
            divisions = await cascade("DistrictCode", "DivisionalSecretariatCode", district)
            tree[province][district] = {}
            for ds in divisions:
                tree[province][district][ds] = (
                    await cascade("DivisionalSecretariatCode", "GramaNiladhariDivisionsCode", ds) if with_gn else None
                )
            say(f"  {district}: {len(divisions)} DS divisions"
                + (f", {sum(len(v or []) for v in tree[province][district].values())} GN divisions" if with_gn else ""))
    return tree


def save(knowledge: dict[str, Any], path: str) -> None:
    with open(path, "w") as f:
        json.dump(knowledge, f, indent=1, ensure_ascii=False)
