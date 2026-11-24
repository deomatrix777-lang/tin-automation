# IRD portal inspection (Automation 2)

Inspected 24 Nov 2026, read-only, from public pages. No form was filled, no
CAPTCHA was attempted, nothing was submitted, no login was used.

## Where online TIN registration happens

| What | URL |
| --- | --- |
| IRD website (English) | https://www.ird.gov.lk/en/sitepages/default.aspx |
| Registration overview and guides | https://www.ird.gov.lk/en/eServices/sitepages/Registration.aspx?menuid=180101 |
| Access to e-Services | https://www.ird.gov.lk/en/eServices/SitePages/Access%20To%20e-Services.aspx?menuid=1803 |
| **Online TIN registration (RAMIS)** | https://eservices.ird.gov.lk/Registration/TINRegistration/ShowRequestHeader |
| PIN request (for e-Services login) | https://eservices.ird.gov.lk/Registration/PINRequest/ShowPINRequestDetail |
| Authorise staff / tax agent | https://eservices.ird.gov.lk/Authentication/LoginforAuthorisation |
| Verify a registration | https://eservices.ird.gov.lk/Registration/verifyirdinformation/index |

The portal is RAMIS (Revenue Administration Management Information System),
an ASP.NET MVC app using Kendo UI widgets and anti-forgery tokens.

## What the registration form does

1. **First screen:** "Registration type" dropdown plus a **CAPTCHA image**
   (`/DefaultCaptcha/Generate`) that must be typed before anything else
   loads. A person must solve it every time. We will not automate, bypass or
   send it to a solving service.
2. **Following screens:** loaded by the server only after the CAPTCHA, so they
   could not be read without solving it. The page script shows they include
   purpose of registration, province and district, a **file upload area**
   (supporting documents are uploaded into the form) and a print/remarks step.
3. **Registration types offered** (value = code):
   INDIVIDUAL LOCAL = 1, INDIVIDUAL FOREIGNER = 2, REGISTERED COMPANY = 3,
   PARTNERSHIP = 4, NGO = 5, CHARITY = 6, CO-OP = 7, ASSOCIATIONS & CLUBS = 8,
   GOVERNMENT INSTITUTIONS = 9, SEMI GOVERNMENT = 10, PROVIDENT FUND = 11,
   TRUST = 12, JOINT VENTURE = 13, PROJECTS = 14, EMBASSIES = 15,
   FOREIGN COMPANY = 17, BRANCH = 18, OTHERS = 19, INDIVIDUAL CHILD = 20,
   NON-RESIDENT DIGITAL SERVICE PROVIDERS = 21.

### How our four types map

| Our type | IRD registration type |
| --- | --- |
| Individual | INDIVIDUAL LOCAL (1) |
| Sole proprietorship | INDIVIDUAL LOCAL (1), with the business added through "Add Business" (confirmed in the IRD guides below) |
| Partnership | PARTNERSHIP (4) |
| Private limited company | REGISTERED COMPANY (3) |

## Rules and limits found

- No `robots.txt` on eservices.ird.gov.lk (404). The website disclaimer only
  limits IRD's liability. No published terms forbidding assisted or automated
  form filling were found, but none allowing it either.
- The IRD offers an official route for acting for someone else: **registered
  tax agents**, whom a taxpayer authorises in e-Services. That route needs
  the customer's TIN and PIN first, so it helps with later work (returns), not
  with the first TIN registration itself.
- The CAPTCHA on the first screen confirms the IRD expects a person at the
  start of each application.

## Recommended design for Automation 2

The browser does the typing and uploading; a staff member stays in control.

1. An admin opens a paid registration (PAYMENT_CONFIRMED) and clicks
   **Prepare IRD application**. Status → IRD_AUTOMATION_RUNNING.
2. A Playwright browser opens **visibly on the staff member's computer** at the
   registration page, and selects the registration type.
3. **The staff member types the CAPTCHA** and clicks Next themselves. The
   automation waits for the next screen and never touches the CAPTCHA.
4. The automation fills in only values stored in Firestore (customer answers
   checked by the AI step) and uploads the documents from Google Drive. Any
   field it has no value for is left empty and listed. It never guesses.
5. It stops before the final submit, saves screenshots of every screen to the
   customer's `06_IRD_SUBMISSION` Drive folder. Status →
   WAITING_FOR_HUMAN_REVIEW.
6. The staff member checks the screens, then clicks **Authorise submission** in
   our dashboard (admin-only, SUBMISSION_AUTHORIZED), and presses the portal's
   own Submit button themselves.
7. The staff member records the IRD acknowledgement / TIN in the dashboard →
   SUBMITTED, then COMPLETED once the TIN is issued.

Every IRD-side click that commits something is done by a person. If the
portal shows an error, a changed layout or any unexpected page, the
automation stops and hands over; it does not retry or work around it.

## Form fields, from the IRD's own guides

Sources (downloaded 24 Nov 2026 from ird.gov.lk):
"How to register as a taxpayer" (TIN Registration v0 11, 12 pages) and
"Taxpayer Guidelines for Registration and Update" (TPR_Guidelines_2026_E, 12 pages).

**Sole proprietors** register as **INDIVIDUAL LOCAL** and add the business
with "Add Business" plus the Business Registration Certificate. There is no
separate type.

### Individual (INDIVIDUAL LOCAL), `*` = mandatory

| Section | Field | We have it? |
| --- | --- | --- |
| Personal | * Applicant reference no. (NIC) | yes: `nic` |
| | * Full name (English) | yes: `full_name` |
| | Full name (Sinhala), (Tamil) | no (optional) |
| | * Name with initials (English) + title dropdown | **no** |
| | * Date of birth | yes: `dob` |
| | * Country of birth | **no** |
| | * Gender | **no** (the NIC encodes it, but ask, do not derive silently) |
| | * Preferred language | **no** |
| | * Preferred mode of communication | **no** |
| | Website URL | no (optional) |
| Permanent address | * Address (English); premises no., unit no., postal code | partly: one free-text `address` |
| | * Province, * District, * Divisional secretariat, * Grama niladhari division | **no** |
| Residential address | * Address (English) | partly: same `address` |
| Contact | Mobile, Office, Home, Email | yes: `phone`, `email` |
| Bank | Bank name, Account no. | no (optional) |
| Business (sole proprietor, per business) | * Name of business | yes: `business_name` |
| | * Registration no. | yes: `business_reg_no` |
| | * Principal activity of business (3-level dropdown) | **no** |
| | * Date of commencement | **no** |
| | * BOI registered (yes/no), * Is it primary business (yes/no) | **no** |
| | * Business address (English) | yes: `business_address` |
| Documents | Document type + sub-type, then upload | yes, files in Drive |
| Purpose | * Purpose of registration (e.g. TAX PURPOSE) + remarks | **no** |
| Declaration | Submit = declaring the information is true | the customer must agree |

### Registered company (REGISTERED COMPANY)

| Field | We have it? |
| --- | --- |
| * Applicant reference no. (ROC number) | yes: `company_reg_no` |
| * Name of company (English) | yes: `company_name` |
| * Company type | **no** |
| * Date of incorporation | **no** (on the certificate, but must be confirmed) |
| * Date of commencement | **no** |
| * Principal activity of business | **no** |
| * Preferred language, * Preferred mode of communication | **no** |
| * BOI registered (+ start/end dates if yes) | **no** |
| * Has a parent company (+ local/foreign, ROC or TIN if yes) | **no** |
| * Registered address (+ province, district, etc. as for individuals) | partly: `registered_address` |
| Contact and bank details | partly: `phone`, `email` |
| Directors: searched by TIN / NIC / passport, then shown and saved | yes: director NICs and names |
| Documents | partly, see below |
| * Purpose of registration | **no** |
| Declaration: * Name, * Designation, * Contact number of the person declaring | **no** |

Partnerships use the PARTNERSHIP type; the guide shows no separate
screens for it, so its fields still need checking on the live form.

### Documents the IRD asks for

- **Individual:** NIC; Business Registration Certificate if a proprietorship
  is added; **proof of address** (utility bill, bank statement or pass book,
  or Grama Niladhari certificate) **if the address differs from the NIC**.
- **Partnership:** Partnership Registration Certificate; NIC of every partner.
- **Registered company:** Certificate of Incorporation (Form 2A/2D/41/42);
  **Form 01/05/40** and **all Form 20s** certified by the Registrar of
  Companies; NIC of every director; **Form 13** (if applicable); **Form 18**
  (if a Form 20 is used to recognise a director's signature);
  **Articles of Association**; BOI certificate and agreement (if BOI).

We currently collect only the NICs and the first certificate. The company
flow is missing most of its documents.

## Gaps to close before building the automation

**Update:** items 1, 2 and 4 are now in the WhatsApp flow
(`backend/app/conversation/flows.py`). The province is filled in from the
district. Title, contact-mode and purpose answers are kept as the customer
wrote them and still need matching to the IRD dropdown lists. Form 18 is not
asked for yet.

1. **Ask the customer for the missing mandatory fields** in the WhatsApp flow
   (bold "no" above): name with initials and title, gender, country of birth,
   preferred language and mode of communication, province / district /
   divisional secretariat / GN division, purpose of registration, and for
   businesses the principal activity, commencement date, BOI and
   primary-business answers. For companies: company type, incorporation
   date, parent company, and who signs the declaration (name, designation,
   phone).
2. **Ask for the missing documents**, mainly the company forms, Articles of
   Association, and proof of address when it differs from the NIC.
3. **Dropdown values** (principal activity, province, district, divisional
   secretariat, GN division, bank, company type, purpose) must match the IRD
   lists exactly. Read them from the live form once a staff member has
   passed the CAPTCHA, then offer them as choices. Never let the automation
   pick the closest match on its own.
4. **Declaration and consent:** submitting declares the information is true,
   and there are penalties for incorrect information. The customer must
   explicitly confirm the summary and agree that your staff submit for them,
   recorded in the audit log, before any submission.
5. **Directors** are found by TIN/NIC search in the company form. What
   happens for a director the IRD does not yet know needs checking on the
   live form.
6. **People:** decide who at your company solves the CAPTCHA and does the
   final review and submit.

## Automation 2 as built (`backend/app/ird/`)

| File | Does |
| --- | --- |
| `plan.py` | Turns a registration into the list of IRD fields to fill, documents to attach and steps for staff. No browser. |
| `portal.py` | Drives the form in a visible Chrome window. Types, sets dropdowns (exact match only), ticks Yes/No and attaches files. Never presses a button or link, never touches the CAPTCHA. |
| `runner.py` | Checks payment and the customer's declaration, moves the status, runs the portal, saves the report and a screenshot to Firestore and Drive `06_IRD_PREPARATION`. |
| `__main__.py` | The staff command. |

Run from `backend/` on a staff computer with Google Chrome:

```bash
.venv/bin/python -m app.ird inspect --type "INDIVIDUAL LOCAL" --out ird_form_individual.json
.venv/bin/python -m app.ird prepare TIN-2026-0001
```

`inspect` is read-only: after you pass the CAPTCHA it saves every label,
input and dropdown option, so the label texts in `plan.py` and the provisional
lists (title, contact mode, document sub-types) can be checked against the
live form. Do this once per registration type before the first real run.

After `prepare`, the dashboard shows what still needs a person. The steps are
Authorise submission (admin), then Save and Submit on the IRD site (a person),
then Record submission with the acknowledgement number, then Complete with the
TIN. The customer gets a WhatsApp message at the last two steps.

## Live form check (24 Nov 2026, INDIVIDUAL LOCAL)

Read with `python -m app.ird inspect` after a staff member passed the CAPTCHA.
Nothing was filled in.

- The plan now uses the form's **element ids** (stable ASP.NET model names) and
  falls back to labels only when an id is not on the page.
- Fields the guide did not show, now asked on WhatsApp: **Resident status**,
  **Citizenship**, **Dual citizenship** (+ country), **Civil status** (+ spouse
  name and NIC), **Profession** (IRD list), **Source of income** (staff tick the
  boxes from the customer's answer).
- WhatsApp choices now use the IRD lists: contact mode EMAIL / MAIL / SMS;
  purpose TAX PURPOSE, INCOME TAX CLEARANCE, ... OTHERS (+ remarks); titles
  MR, MRS, MISS, MS, DR, REV, PROF.
- Sub document types offered: AW BILL, BILL OF LADING, CERTIFICATION, COM
  INVOICE, NATIONAL IDENTITY CARD, OTHER SUPPORTING DOCUMENTS. NICs use
  NATIONAL IDENTITY CARD; other papers use OTHER SUPPORTING DOCUMENTS.
- District, DS and GN lists load only after the province is chosen, so their
  spellings are checked during `prepare`; a spelling the IRD does not list is
  reported, not guessed.
- The upload row has a "Select Files" **button**, not a visible file box. If
  the automation finds no file input, it reports it and staff attach the file.

## Live form check (24 Nov 2026, REGISTERED COMPANY and PARTNERSHIP)

- Both forms are now mapped by element id: reference (ROC for companies, BR
  for partnerships), name, dates, language and contact mode, BOI, registered
  address with province / district / DS / GN, mobile, email and purpose.
  Companies also get Company type = PRIVATE LIMITED (the only kind we
  register), date of incorporation and parent company.
- Both forms require a **Salutation** (a type-ahead box) and the **Principal
  activity** is a type-ahead search too. Staff choose both; the customer's
  activity description is shown to them.
- Directors and partners were not on the first screen; staff add them (search
  by NIC) as listed in the run report.
- Partnerships are asked about BOI on WhatsApp now, as the form requires it.
- Company document sub-types include ARTICALS OF ASSOCIATION (IRD spelling),
  FORM 01, FORM 2A/2C/2D, FORM 40/41/42 and OTHER SUPPORTING DOCUMENTS; there is
  no FORM 20 or FORM 13 option. Partnerships have BUSINESS REGISTRATION.

## Rehearsals on the live form (24 Nov 2026)

`python -m app.ird rehearse --type …` fills the live form with made-up sample
data and never presses Next, Save or Submit. Final result on all three forms:
every field filled and the sample file attached, with no IRD messages left on
the page. NIC boxes are left empty in rehearsals because the IRD checks NIC
numbers against its records.

What the rehearsals taught us:
- **Dates must be `yyyy-MM-dd`.** Typing `15/01/1990` made the IRD site fail
  with "Unknown server encountered". Dates are now set through the date picker
  and read back.
- A real choice fires both the widget's change event and the input's own
  change event; the page needs both (e.g. to unlock "If others, please specify").
- Fill in the form's order (`FORM_ORDER` in `plan.py`), otherwise the page shows
  "X is required" for fields filled later.
- The IRD upper-cases some text boxes; that is not a mismatch.
- If the page turns into the IRD error page, the run stops at once and reports
  the IRD's message.
