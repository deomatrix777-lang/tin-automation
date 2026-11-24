import { useEffect, useState } from "react";
import { useAuth } from "../auth/AuthProvider";
import { apiFetch, type AdminProfile } from "../lib/api";

type BackendState =
  | { kind: "loading" }
  | { kind: "ok"; profile: AdminProfile }
  | { kind: "error"; message: string };

export function DashboardPage() {
  const { user, logout } = useAuth();
  const [backend, setBackend] = useState<BackendState>({ kind: "loading" });

  useEffect(() => {
    apiFetch<AdminProfile>("/api/me")
      .then((profile) => setBackend({ kind: "ok", profile }))
      .catch((err: Error) => setBackend({ kind: "error", message: err.message }));
  }, []);

  return (
    <div className="shell">
      <header className="topbar">
        <strong>TIN Admin</strong>
        <div className="topbar-right">
          <span className="muted">{user?.email}</span>
          <button className="btn secondary small" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>

      <main className="content">
        <h1>Overview</h1>
        <p className="muted">
          Customer registrations, payments and IRD automation will appear here.
        </p>

        <section className="card">
          <h2>System check</h2>
          <dl className="checks">
            <dt>Firebase sign-in</dt>
            <dd className="ok">Signed in as admin</dd>
            <dt>Backend API</dt>
            {backend.kind === "loading" && <dd className="muted">Checking…</dd>}
            {backend.kind === "ok" && (
              <dd className="ok">Connected · role {backend.profile.role}</dd>
            )}
            {backend.kind === "error" && (
              <dd className="bad">Not reachable: {backend.message}</dd>
            )}
          </dl>
        </section>
      </main>
    </div>
  );
}
