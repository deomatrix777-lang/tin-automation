import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { useAuth } from "../auth/AuthProvider";

export function Shell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  return (
    <div className="shell">
      <header className="topbar">
        <nav className="nav">
          <strong>TIN Admin</strong>
          <NavLink to="/" end>
            Overview
          </NavLink>
          <NavLink to="/registrations">Registrations</NavLink>
        </nav>
        <div className="topbar-right">
          <span className="muted">{user?.email}</span>
          <button className="btn secondary small" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>
      <main className="content">{children}</main>
    </div>
  );
}
