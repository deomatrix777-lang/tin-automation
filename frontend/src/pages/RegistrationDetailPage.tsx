import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Shell } from "../components/Shell";
import { OutcomeBadge, StatusBadge } from "../components/StatusBadge";
import { apiFetch, STATUS_LABELS, TYPE_LABELS, type IrdInfo, type RegistrationDetail, type RegistrationStatus } from "../lib/api";

const FIELD_LABELS: Record<string, string> = {
  full_name: "Full name",
  title: "Title",
  name_with_initials: "Name with initials",
  nic: "NIC number",
  dob: "Date of birth",
  gender: "Gender",
  country_of_birth: "Country of birth",
  address: "Permanent address",
  district: "District",
  province: "Province",
  ds_division: "Divisional secretariat",
  gn_division: "Grama Niladhari division",
  address_matches_nic: "Address same as on NIC",
  residential_same: "Lives at permanent address",
  residential_address: "Residential address",
  business_name: "Business name",
  partnership_name: "Partnership name",
  company_name: "Company name",
  business_reg_no: "Business registration no.",
  company_reg_no: "Company registration no.",
  incorporation_date: "Date of incorporation",
  commencement_date: "Date business started",
  principal_activity: "Main business activity",
  business_address: "Business address",
  registered_address: "Registered address",
  address_changed: "Registered address changed",
  boi_registered: "Registered with BOI",
  boi_start: "BOI start date",
  boi_end: "BOI end date",
  primary_business: "Main business",
  has_parent: "Has a parent company",
  parent_location: "Parent company is",
  parent_reference: "Parent company ROC/TIN",
  email: "Email",
  phone: "Contact number",
  preferred_language: "Preferred language",
  contact_mode: "Preferred contact",
  purpose: "Purpose of registration",
  declarant_name: "Declaration signed by",
  declarant_designation: "Signer's position",
  declarant_phone: "Signer's phone",
};

const RESULT_TONE: Record<string, string> = { PASSED: "good", NEEDS_REVIEW: "warn", NEEDS_CORRECTION: "bad" };
const VALIDATION_STARTABLE: RegistrationStatus[] = ["CUSTOMER_RECEIVED", "AI_VALIDATION", "NEEDS_CORRECTION"];

type People = { name?: string; nic?: string }[];

export function RegistrationDetailPage() {
  const { ref = "" } = useParams();
  const [data, setData] = useState<RegistrationDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiFetch<RegistrationDetail>(`/api/registrations/${encodeURIComponent(ref)}`)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((err: Error) => setError(err.message));
  }, [ref]);

  useEffect(load, [load]);

  async function act(path: string, body: unknown, done: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiFetch(`/api/registrations/${encodeURIComponent(ref)}/${path}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setNotice(done);
      load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!data) {
    return (
      <Shell>
        <p>
          <Link to="/registrations">← Registrations</Link>
        </p>
        {error ? <p className="alert error">{error}</p> : <p className="muted">Loading…</p>}
      </Shell>
    );
  }

  const { customer, documents, validation, status_history } = data;
  const status = customer.registration_status;
  const ai = customer.ai_validation ?? {};
  const details = customer.details;
  const people = (["directors", "partners"] as const).flatMap((group) =>
    ((details[group] as People | undefined) ?? []).map((p, i) => ({
      role: group === "directors" ? "Director" : "Partner",
      n: i + 1,
      ...p,
    })),
  );
  const cleared = ai.outcome === "PASSED" || Boolean(ai.approved_by);

  return (
    <Shell>
      <p>
        <Link to="/registrations">← Registrations</Link>
      </p>
      <div className="page-head">
        <div>
          <h1>{customer.reference}</h1>
          <p className="muted">
            {customer.display_name} · {TYPE_LABELS[customer.customer_type] ?? customer.customer_type}
          </p>
        </div>
        <StatusBadge status={status} />
      </div>

      {error && <p className="alert error" role="alert">{error}</p>}
      {notice && <p className="alert info" role="status">{notice}</p>}

      <section className="card">
        <h2>Next step</h2>
        {IRD_STATUSES.includes(status) && (status !== "FAILED" || data.customer.payment_confirmed) ? (
          <IrdStep
            status={status}
            reference={data.customer.reference}
            ird={data.customer.ird ?? null}
            busy={busy}
            act={(path, body, done) => void act(path, body, done)}
          />
        ) : (
        <NextStep
          status={status}
          aiOutcome={ai.outcome}
          cleared={cleared}
          busy={busy}
          onValidate={() => void act("validate", {}, "AI check finished.")}
          onApprove={(note) => void act("approve-validation", { note }, "Approved. Filing in Google Drive if it is set up.")}
          onOrganize={() => void act("organize", {}, "Filed in Google Drive. Waiting for payment.")}
          onConfirmPayment={(body) => void act("confirm-payment", body, "Payment confirmed.")}
        />
        )}
      </section>

      <div className="grid-2">
        <section className="card">
          <h2>Details</h2>
          <dl className="checks">
            {Object.entries(FIELD_LABELS)
              .filter(([k]) => details[k] !== undefined)
              .map(([k, label]) => (
                <div key={k} className="dl-row">
                  <dt>{label}</dt>
                  <dd>{String(details[k])}</dd>
                </div>
              ))}
            <div className="dl-row">
              <dt>WhatsApp</dt>
              <dd>+{customer.whatsapp_id}</dd>
            </div>
          </dl>
          {people.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Role</th>
                    <th>Name</th>
                    <th>NIC</th>
                  </tr>
                </thead>
                <tbody>
                  {people.map((p) => (
                    <tr key={`${p.role}-${p.n}`}>
                      <td>
                        {p.role} {p.n}
                      </td>
                      <td>{p.name}</td>
                      <td>{p.nic}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card">
          <h2>Documents</h2>
          {customer.drive?.folder_url && (
            <p>
              <a href={customer.drive.folder_url} target="_blank" rel="noreferrer">
                Open Google Drive folder
              </a>
            </p>
          )}
          <ul className="plain-list">
            {documents.map((d) => (
              <li key={d.id}>
                <span>{d.label}</span>
                {d.drive_file_id ? (
                  <a href={`https://drive.google.com/file/d/${d.drive_file_id}/view`} target="_blank" rel="noreferrer">
                    View
                  </a>
                ) : (
                  <span className="muted">Not in Drive yet</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section className="card">
        <div className="page-head">
          <h2>AI check</h2>
          <OutcomeBadge outcome={validation?.outcome} approved={Boolean(ai.approved_by)} />
        </div>
        {ai.approval_note && <p className="muted">Admin note: {ai.approval_note}</p>}
        {!validation && <p className="muted">Not run yet.</p>}
        {validation && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Item</th>
                  <th>Customer said</th>
                  <th>Document shows</th>
                  <th>Confidence</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {validation.checks.map((c, i) => (
                  <tr key={i}>
                    <td>
                      {c.subject} · {c.field}
                    </td>
                    <td>{c.expected ?? "–"}</td>
                    <td>{c.found ?? "–"}</td>
                    <td>{c.confidence != null ? `${Math.round(c.confidence * 100)}%` : "–"}</td>
                    <td>
                      <span className={`badge ${RESULT_TONE[c.severity] ?? ""}`}>{c.result.replaceAll("_", " ").toLowerCase()}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card">
        <h2>History</h2>
        <ol className="history">
          {status_history.map((h, i) => (
            <li key={i}>
              {STATUS_LABELS[h.from as RegistrationStatus] ?? h.from} → <strong>{STATUS_LABELS[h.to as RegistrationStatus] ?? h.to}</strong>
              <span className="muted"> · {h.actor}{h.note ? ` · ${h.note}` : ""}</span>
            </li>
          ))}
          {status_history.length === 0 && <li className="muted">Received, no changes yet.</li>}
        </ol>
      </section>
    </Shell>
  );
}

type NextStepProps = {
  status: RegistrationStatus;
  aiOutcome?: string;
  cleared: boolean;
  busy: boolean;
  onValidate: () => void;
  onApprove: (note: string) => void;
  onOrganize: () => void;
  onConfirmPayment: (body: { payment_reference: string; amount_lkr: number | null; note: string }) => void;
};

function NextStep({ status, aiOutcome, cleared, busy, onValidate, onApprove, onOrganize, onConfirmPayment }: NextStepProps) {
  const [note, setNote] = useState("");
  const [slip, setSlip] = useState("");
  const [amount, setAmount] = useState("");

  if (status === "WAITING_FOR_PAYMENT_CONFIRMATION") {
    const submit = (e: FormEvent) => {
      e.preventDefault();
      if (!window.confirm(`Confirm payment ${slip}? This starts the IRD application and cannot be undone here.`)) return;
      onConfirmPayment({ payment_reference: slip.trim(), amount_lkr: amount ? Number(amount) : null, note: note.trim() });
    };
    return (
      <form className="stack" onSubmit={submit}>
        <p className="muted">Check the payment in the bank account first. Only then confirm it here.</p>
        <label htmlFor="slip">Bank slip / transfer reference</label>
        <input id="slip" value={slip} onChange={(e) => setSlip(e.target.value)} required minLength={3} />
        <label htmlFor="amount">Amount (LKR, optional)</label>
        <input id="amount" type="number" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} />
        <label htmlFor="pnote">Note (optional)</label>
        <input id="pnote" value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn" type="submit" disabled={busy || slip.trim().length < 3}>
          Payment done
        </button>
      </form>
    );
  }

  if (status === "AI_VALIDATION" && aiOutcome === "NEEDS_REVIEW" && !cleared) {
    return (
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          onApprove(note);
        }}
      >
        <p className="muted">The AI was not sure about some items. Compare them with the documents, then approve or ask the customer to fix them.</p>
        <label htmlFor="anote">What did you check?</label>
        <textarea id="anote" rows={3} value={note} onChange={(e) => setNote(e.target.value)} required />
        <div className="row">
          <button className="btn" type="submit" disabled={busy || !note.trim()}>
            Approve
          </button>
          <button className="btn secondary" type="button" disabled={busy} onClick={onValidate}>
            Run AI check again
          </button>
        </div>
      </form>
    );
  }

  if (status === "AI_VALIDATION" && cleared) {
    return (
      <div className="stack">
        <p className="muted">Documents are cleared. File them in Google Drive to ask the customer for payment.</p>
        <button className="btn" disabled={busy} onClick={onOrganize}>
          File in Google Drive
        </button>
      </div>
    );
  }

  if (VALIDATION_STARTABLE.includes(status)) {
    return (
      <div className="stack">
        <p className="muted">
          {status === "NEEDS_CORRECTION"
            ? "The customer was asked on WhatsApp to re-send what was flagged. The AI check runs again by itself when they finish. If they cannot fix it there, contact them and run the check yourself."
            : "The AI check has not finished for this registration."}
        </p>
        <button className="btn" disabled={busy} onClick={onValidate}>
          {busy ? "Checking…" : "Run AI check"}
        </button>
      </div>
    );
  }

  return <p className="muted">No action needed right now.</p>;
}

const IRD_STATUSES: RegistrationStatus[] = [
  "PAYMENT_CONFIRMED",
  "IRD_AUTOMATION_RUNNING",
  "WAITING_FOR_HUMAN_REVIEW",
  "SUBMISSION_AUTHORIZED",
  "SUBMITTED",
  "COMPLETED",
  "FAILED",
];

const STATUS_WORDS: Record<string, string> = {
  missing: "No answer from the customer",
  not_found: "Field not found on the form",
  no_match: "No exact option in the IRD list",
  mismatch: "Form shows a different value",
  error: "Error",
};

type IrdStepProps = {
  status: RegistrationStatus;
  reference: string;
  ird: IrdInfo | null;
  busy: boolean;
  act: (path: string, body: unknown, done: string) => void;
};

function IrdStep({ status, reference, ird, busy, act }: IrdStepProps) {
  const [text, setText] = useState("");
  const command = `.venv/bin/python -m app.ird prepare ${reference}`;
  const run = ird?.last_run;

  const howToRun = (
    <>
      <p className="muted">
        On a staff computer, in the <code>backend</code> folder, run the command below. Chrome opens the IRD form; you type the
        CAPTCHA and click Next, then the form is filled in for you. Nothing is submitted.
      </p>
      <pre className="code">{command}</pre>
    </>
  );

  const runReport = run && (
    <div className="stack">
      <p className="muted">
        Last preparation: {run.outcome} at {new Date(run.finished_at || run.started_at).toLocaleString()} by {run.run_by}.
        Filled {run.counts.filled ?? 0} field(s).
      </p>
      {run.error && <p className="alert error">{run.error}</p>}
      {run.results.some((r) => r.status !== "filled") && (
        <>
          <h3>Fill or check on the IRD form</h3>
          <ul className="plain-list">
            {run.results
              .filter((r) => r.status !== "filled")
              .map((r, i) => (
                <li key={i}>
                  <strong>{r.label}</strong>
                  {r.section ? ` (${r.section})` : ""}: {STATUS_WORDS[r.status] ?? r.status}
                  {r.value ? ` — "${r.value}"` : ""} {r.detail && <span className="muted">{r.detail}</span>}
                </li>
              ))}
          </ul>
        </>
      )}
      {run.manual.length > 0 && (
        <>
          <h3>Do by hand on the IRD form</h3>
          <ul className="plain-list">
            {run.manual.map((m, i) => (
              <li key={i}>{m}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );

  switch (status) {
    case "PAYMENT_CONFIRMED":
      return <div className="stack">{howToRun}</div>;
    case "IRD_AUTOMATION_RUNNING":
      return <p className="muted">The IRD form is being prepared on a staff computer.</p>;
    case "FAILED":
      return (
        <div className="stack">
          {runReport}
          <p className="muted">Nothing was submitted. Fix the problem and prepare the form again:</p>
          <pre className="code">{command}</pre>
        </div>
      );
    case "WAITING_FOR_HUMAN_REVIEW":
      return (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            if (!window.confirm("Authorise submission? Only do this after checking every screen of the IRD form.")) return;
            act("authorize-submission", { note: text.trim() }, "Submission authorised. Press Save and Submit on the IRD site.");
          }}
        >
          {runReport}
          <p className="muted">
            Check every screen in the open browser against the customer's details and documents. Then authorise here, and
            press Save and Submit on the IRD site yourself. If the browser was closed, prepare it again:
          </p>
          <pre className="code">{command}</pre>
          <label htmlFor="authnote">What did you check?</label>
          <textarea id="authnote" rows={3} value={text} onChange={(e) => setText(e.target.value)} required minLength={3} />
          <button className="btn" type="submit" disabled={busy || text.trim().length < 3}>
            Authorise submission
          </button>
        </form>
      );
    case "SUBMISSION_AUTHORIZED":
      return (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            act("mark-submitted", { acknowledgement_number: text.trim() }, "Recorded as submitted. The customer was told.");
          }}
        >
          <p className="muted">After you press Submit on the IRD site, enter the acknowledgement number it shows.</p>
          <label htmlFor="ack">IRD acknowledgement number</label>
          <input id="ack" value={text} onChange={(e) => setText(e.target.value)} required minLength={3} />
          <button className="btn" type="submit" disabled={busy || text.trim().length < 3}>
            Record submission
          </button>
        </form>
      );
    case "SUBMITTED":
      return (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            if (!window.confirm(`Send TIN ${text.trim()} to the customer and complete this registration?`)) return;
            act("complete", { tin: text.trim() }, "Completed. The customer was sent their TIN.");
          }}
        >
          <p className="muted">
            Submitted to the IRD (acknowledgement {ird?.acknowledgement_number}). When the IRD issues the TIN, enter it here.
          </p>
          <label htmlFor="tin">TIN (9 digits)</label>
          <input id="tin" value={text} onChange={(e) => setText(e.target.value)} required pattern="\d{9}" inputMode="numeric" />
          <button className="btn" type="submit" disabled={busy || !/^\d{9}$/.test(text.trim())}>
            Complete registration
          </button>
        </form>
      );
    default:
      return <p className="muted">Completed. TIN: {ird?.tin ?? "-"}.</p>;
  }
}
