# SL TIN Automation

Sri Lanka TIN registration automation: WhatsApp intake, Claude validation,
Firebase records, Google Drive filing, admin review, and human-supervised IRD
submission.

Firebase project: `tin-automation-01`

## Layout

| Path | What it is |
| --- | --- |
| `frontend/` | React + TypeScript admin dashboard (Vite) |
| `backend/` | Python FastAPI API, Firebase Admin SDK |
| `backend/scripts/create_admin.py` | Grants or revokes admin access |
| `firestore.rules` | Denies all direct browser access; the backend does all reads and writes |
| `firebase.json` | Hosting serves `frontend/dist`; Firestore rules and indexes |

## Security model (milestone 1)

- Admins sign in with Firebase Authentication (email + password).
- Admin access is a custom claim `admin: true`. Only `create_admin.py` sets it.
- Every API route depends on `require_admin` (`backend/app/auth.py`), which
  verifies the ID token, checks for revocation and requires the claim.
- Firestore rules block all client access. Customers never touch Firestore.
- Grants and revocations are written to `audit_logs`.
- Admin browser sessions end when the tab closes.

## One-time setup

1. Firebase console → **Authentication** → **Get started** → **Email/Password** → **Enable** → **Save**.
2. Give the backend local Google credentials (opens a browser):

   ```bash
   gcloud auth application-default login
   gcloud auth application-default set-quota-project tin-automation-01
   ```

3. Create the first admin. You are asked to type a password (12+ characters):

   ```bash
   cd backend
   .venv/bin/python -m scripts.create_admin you@example.com
   ```

## Run locally

Backend (terminal 1):

```bash
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Frontend (terminal 2):

```bash
cd frontend
npm run dev -- --port 5174
```

Open http://localhost:5174 and sign in.

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
cd frontend && npm run build
```

## Deploy the dashboard

```bash
firebase deploy --only hosting,firestore:rules
```

The deployed dashboard calls `VITE_API_BASE_URL` (now `http://localhost:8000`),
so the backend must run on the same computer until it is hosted.

## Revoke an admin

```bash
cd backend
.venv/bin/python -m scripts.create_admin someone@example.com --revoke
```
