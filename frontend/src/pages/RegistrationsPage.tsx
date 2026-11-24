import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Shell } from "../components/Shell";
import { OutcomeBadge, StatusBadge } from "../components/StatusBadge";
import {
  apiDownload,
  apiFetch,
  STATUS_LABELS,
  TYPE_LABELS,
  type RegistrationStatus,
  type RegistrationSummary,
} from "../lib/api";

export function RegistrationsPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [rows, setRows] = useState<RegistrationSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setRows(null);
    setError(null);
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    apiFetch<RegistrationSummary[]>(`/api/registrations${query}`)
      .then(setRows)
      .catch((err: Error) => setError(err.message));
  }, [status]);

  return (
    <Shell>
      <div className="page-head">
        <h1>Registrations</h1>
        <button
          className="btn secondary small"
          onClick={() => void apiDownload("/api/reports/master.xlsx", "TIN_master_report.xlsx").catch((e: Error) => setError(e.message))}
        >
          Download master report
        </button>
      </div>

      <label className="inline-field">
        Status
        <select
          value={status}
          onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {})}
        >
          <option value="">All</option>
          {(Object.keys(STATUS_LABELS) as RegistrationStatus[]).map((s) => (
            <option key={s} value={s}>
              {STATUS_LABELS[s]}
            </option>
          ))}
        </select>
      </label>

      {error && <p className="alert error">{error}</p>}
      {!rows && !error && <p className="muted">Loading…</p>}
      {rows && rows.length === 0 && <p className="muted">No registrations{status ? " with this status" : " yet"}.</p>}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Reference</th>
                <th>Name</th>
                <th>Type</th>
                <th>Status</th>
                <th>AI check</th>
                <th>Received</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.reference}>
                  <td>
                    <Link to={`/registrations/${r.reference}`}>{r.reference}</Link>
                  </td>
                  <td>{r.display_name ?? "–"}</td>
                  <td>{TYPE_LABELS[r.customer_type] ?? r.customer_type}</td>
                  <td>
                    <StatusBadge status={r.registration_status} />
                  </td>
                  <td>
                    <OutcomeBadge outcome={r.ai_outcome} approved={r.ai_approved} />
                  </td>
                  <td className="muted">{new Date(r.created_at).toLocaleDateString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Shell>
  );
}
