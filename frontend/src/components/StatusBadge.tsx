import { STATUS_LABELS, type RegistrationStatus } from "../lib/api";

const TONE: Partial<Record<RegistrationStatus, string>> = {
  NEEDS_CORRECTION: "bad",
  FAILED: "bad",
  WAITING_FOR_PAYMENT_CONFIRMATION: "warn",
  WAITING_FOR_HUMAN_REVIEW: "warn",
  COMPLETED: "good",
  PAYMENT_CONFIRMED: "good",
};

export function StatusBadge({ status }: { status: RegistrationStatus }) {
  return <span className={`badge ${TONE[status] ?? ""}`}>{STATUS_LABELS[status] ?? status}</span>;
}

export function OutcomeBadge({ outcome, approved }: { outcome: string | null | undefined; approved?: boolean }) {
  if (!outcome) return <span className="muted">–</span>;
  if (approved) return <span className="badge good">Approved by admin</span>;
  const tone = outcome === "PASSED" ? "good" : outcome === "NEEDS_REVIEW" ? "warn" : "bad";
  const label = outcome === "PASSED" ? "Passed" : outcome === "NEEDS_REVIEW" ? "Needs review" : "Needs correction";
  return <span className={`badge ${tone}`}>{label}</span>;
}
