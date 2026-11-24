import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "./AuthProvider";

export function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, isAdmin, loading, logout } = useAuth();
  const location = useLocation();

  if (loading) {
    return <div className="center-screen muted">Checking access…</div>;
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  if (!isAdmin) {
    return (
      <div className="center-screen">
        <div className="card narrow">
          <h1>Access denied</h1>
          <p className="muted">
            {user.email} is signed in but is not an authorised admin. Ask an existing admin to
            grant access.
          </p>
          <button className="btn secondary" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </div>
    );
  }
  return <>{children}</>;
}
