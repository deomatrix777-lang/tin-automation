import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Shell } from "../components/Shell";
import {
  apiFetch,
  STATUS_LABELS,
  type AdminNotification,
  type AdminProfile,
  type RegistrationStatus,
  type RegistrationSummary,
} from "../lib/api";

const NEEDS_ACTION: RegistrationStatus[] = ["WAITING_FOR_PAYMENT_CONFIRMATION", "AI_VALIDATION", "NEEDS_CORRECTION"];

type Loaded = {
  profile: AdminProfile;
  registrations: RegistrationSummary[];
  notifications: AdminNotification[];
};

export function DashboardPage() {
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<AdminProfile>("/api/me"),
      apiFetch<RegistrationSummary[]>("/api/registrations"),
      apiFetch<AdminNotification[]>("/api/notifications"),
    ])
      .then(([profile, registrations, notifications]) => setData({ profile, registrations, notifications }))
      .catch((err: Error) => setError(err.message));
  }, []);

  const counts = new Map<RegistrationStatus, number>();
  for (const r of data?.registrations ?? []) {
    counts.set(r.registration_status, (counts.get(r.registration_status) ?? 0) + 1);
  }

  return (
    <Shell>
      <h1>Overview</h1>
      {error && <p className="alert error">Backend not reachable: {error}</p>}
      {!data && !error && <p className="muted">Loading…</p>}

      {data && (
        <>
          <section className="stats">
            <div className="stat">
              <span className="stat-value">{data.registrations.length}</span>
              <span className="muted">Registrations</span>
            </div>
            {NEEDS_ACTION.map((s) => (
              <Link key={s} className="stat" to={`/registrations?status=${s}`}>
                <span className="stat-value">{counts.get(s) ?? 0}</span>
                <span className="muted">{STATUS_LABELS[s]}</span>
              </Link>
            ))}
            <Link className="stat" to="/registrations?status=COMPLETED">
              <span className="stat-value">{counts.get("COMPLETED") ?? 0}</span>
              <span className="muted">{STATUS_LABELS.COMPLETED}</span>
            </Link>
          </section>

          <section className="card">
            <h2>Recent activity</h2>
            {data.notifications.length === 0 && <p className="muted">Nothing yet.</p>}
            <ul className="plain-list">
              {data.notifications.slice(0, 10).map((n, i) => (
                <li key={n.id ?? i}>
                  <Link to={`/registrations/${n.customer_ref}`}>{n.message}</Link>
                  <span className="muted">{new Date(n.created_at).toLocaleString()}</span>
                </li>
              ))}
            </ul>
          </section>

          <p className="muted">Signed in as admin ({data.profile.role}). Backend connected.</p>
        </>
      )}
    </Shell>
  );
}
