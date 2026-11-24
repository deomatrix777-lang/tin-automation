import { auth } from "./firebase";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/**
 * Calls the FastAPI backend with the signed-in admin's Firebase ID token.
 * The backend verifies the token and the `admin` custom claim on every request.
 */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const user = auth.currentUser;
  if (!user) throw new ApiError(401, "Not signed in");

  const token = await user.getIdToken();
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      ...init.headers,
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
  });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Body was not JSON; keep the status text.
    }
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

export type AdminProfile = {
  uid: string;
  email: string | null;
  role: string;
};

/** Downloads a file from the backend (for example the master Excel report). */
export async function apiDownload(path: string, fallbackName: string): Promise<void> {
  const user = auth.currentUser;
  if (!user) throw new ApiError(401, "Not signed in");
  const token = await user.getIdToken();
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) throw new ApiError(response.status, response.statusText);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

export type RegistrationStatus =
  | "CUSTOMER_RECEIVED"
  | "AI_VALIDATION"
  | "FILES_ORGANIZED"
  | "WAITING_FOR_PAYMENT_CONFIRMATION"
  | "PAYMENT_CONFIRMED"
  | "IRD_AUTOMATION_RUNNING"
  | "WAITING_FOR_HUMAN_REVIEW"
  | "SUBMISSION_AUTHORIZED"
  | "SUBMITTED"
  | "COMPLETED"
  | "NEEDS_CORRECTION"
  | "FAILED";

export const STATUS_LABELS: Record<RegistrationStatus, string> = {
  CUSTOMER_RECEIVED: "Received",
  AI_VALIDATION: "AI check",
  FILES_ORGANIZED: "Files organised",
  WAITING_FOR_PAYMENT_CONFIRMATION: "Awaiting payment",
  PAYMENT_CONFIRMED: "Payment confirmed",
  IRD_AUTOMATION_RUNNING: "IRD in progress",
  WAITING_FOR_HUMAN_REVIEW: "IRD review",
  SUBMISSION_AUTHORIZED: "Submission approved",
  SUBMITTED: "Submitted",
  COMPLETED: "Completed",
  NEEDS_CORRECTION: "Needs correction",
  FAILED: "Failed",
};

export const TYPE_LABELS: Record<string, string> = {
  INDIVIDUAL: "Individual",
  SOLE_PROPRIETORSHIP: "Sole proprietorship",
  PARTNERSHIP: "Partnership",
  PRIVATE_LIMITED_COMPANY: "Private limited company",
};

export type RegistrationSummary = {
  reference: string;
  display_name: string | null;
  customer_type: string;
  registration_status: RegistrationStatus;
  ai_outcome: "PASSED" | "NEEDS_REVIEW" | "NEEDS_CORRECTION" | null;
  ai_approved: boolean;
  payment_confirmed: boolean;
  phone: string | null;
  created_at: string;
};

export type ValidationCheck = {
  subject: string;
  field: string;
  expected: string | null;
  found: string | null;
  confidence: number | null;
  result: string;
  severity: "PASSED" | "NEEDS_REVIEW" | "NEEDS_CORRECTION";
};

export type RegistrationDetail = {
  customer: {
    reference: string;
    display_name: string | null;
    customer_type: string;
    registration_status: RegistrationStatus;
    payment_confirmed: boolean;
    whatsapp_id: string;
    created_at: string;
    details: Record<string, unknown>;
    ai_validation?: { outcome?: string; approved_by?: string; approval_note?: string } | null;
    drive?: { folder_url?: string } | null;
    ird?: IrdInfo | null;
  };
  documents: {
    id: string;
    doc_key: string;
    label: string;
    mime_type: string;
    status: string;
    drive_file_id?: string | null;
  }[];
  validation: { outcome: string; checks: ValidationCheck[]; errors: Record<string, string> } | null;
  status_history: { from: string; to: string; actor: string; note: string; created_at?: string }[];
};

export type AdminNotification = {
  id?: string;
  customer_ref: string;
  kind: string;
  message: string;
  created_at: string;
};

export type IrdFillResult = { label: string; section: string | null; status: string; value: string | null; detail: string };

export type IrdInfo = {
  last_run?: {
    outcome: string;
    started_at: string;
    finished_at: string;
    run_by: string;
    error: string;
    results: IrdFillResult[];
    manual: string[];
    counts: Record<string, number>;
  };
  screenshot_file_id?: string;
  authorized_by?: string;
  acknowledgement_number?: string;
  tin?: string;
};
