import type { ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./auth/AuthProvider";
import { ProtectedRoute } from "./auth/ProtectedRoute";
import { DashboardPage } from "./pages/DashboardPage";
import { LoginPage } from "./pages/LoginPage";
import { RegistrationDetailPage } from "./pages/RegistrationDetailPage";
import { RegistrationsPage } from "./pages/RegistrationsPage";

const guard = (page: ReactNode) => <ProtectedRoute>{page}</ProtectedRoute>;

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/" element={guard(<DashboardPage />)} />
          <Route path="/registrations" element={guard(<RegistrationsPage />)} />
          <Route path="/registrations/:ref" element={guard(<RegistrationDetailPage />)} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
