"""Grant or revoke admin access to the TIN dashboard.

Run from the backend folder:

    .venv/bin/python -m scripts.create_admin you@example.com
    .venv/bin/python -m scripts.create_admin you@example.com --revoke

If the account does not exist yet, you are asked to type a password for it.
The password is never printed or stored by this script.

Needs Application Default Credentials:
    gcloud auth application-default login
"""

import argparse
import getpass
import sys
from datetime import UTC, datetime

from firebase_admin import auth, firestore

from app.firebase import get_app, get_db

MIN_PASSWORD_LENGTH = 12


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"New password (min {MIN_PASSWORD_LENGTH} characters): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print("Too short, try again.")
            continue
        if getpass.getpass("Repeat password: ") != first:
            print("Passwords do not match, try again.")
            continue
        return first


def audit(db, action: str, target_uid: str, email: str) -> None:
    db.collection("audit_logs").add(
        {
            "action": action,
            "target_uid": target_uid,
            "target_email": email,
            "actor": "cli:create_admin",
            "created_at": firestore.SERVER_TIMESTAMP,
        }
    )


def grant(email: str) -> None:
    app = get_app()
    db = get_db()
    try:
        user = auth.get_user_by_email(email, app=app)
        print(f"Found existing account {email}.")
    except auth.UserNotFoundError:
        print(f"No account for {email} yet. Creating one.")
        user = auth.create_user(email=email, password=ask_password(), app=app)

    auth.set_custom_user_claims(user.uid, {"admin": True, "role": "admin"}, app=app)
    db.collection("admins").document(user.uid).set(
        {
            "email": email,
            "role": "admin",
            "active": True,
            "granted_at": datetime.now(UTC),
        },
        merge=True,
    )
    audit(db, "ADMIN_GRANTED", user.uid, email)
    print(f"Admin access granted to {email}. Sign out and in again to pick it up.")


def revoke(email: str) -> None:
    app = get_app()
    db = get_db()
    user = auth.get_user_by_email(email, app=app)
    auth.set_custom_user_claims(user.uid, None, app=app)
    # Forces existing sessions to fail the backend's check_revoked test.
    auth.revoke_refresh_tokens(user.uid, app=app)
    db.collection("admins").document(user.uid).set(
        {"active": False, "revoked_at": datetime.now(UTC)}, merge=True
    )
    audit(db, "ADMIN_REVOKED", user.uid, email)
    print(f"Admin access revoked for {email}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--revoke", action="store_true", help="remove admin access")
    args = parser.parse_args()
    email = args.email.strip().lower()
    (revoke if args.revoke else grant)(email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
