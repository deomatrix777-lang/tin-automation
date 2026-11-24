"""Admin authentication for API routes.

Every protected route depends on `require_admin`. It verifies the Firebase ID
token sent by the dashboard and requires the `admin` custom claim, which only
backend/scripts/create_admin.py can set. The frontend also hides admin pages,
but this check is the one that counts.
"""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth

from app.firebase import get_app

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AdminUser:
    uid: str
    email: str | None
    role: str


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AdminUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")

    try:
        claims = firebase_auth.verify_id_token(
            credentials.credentials, app=get_app(), check_revoked=True
        )
    except firebase_auth.RevokedIdTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session revoked, sign in again")
    except firebase_auth.UserDisabledError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    except (firebase_auth.InvalidIdTokenError, firebase_auth.ExpiredIdTokenError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")

    if claims.get("admin") is not True:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")

    return AdminUser(
        uid=claims["uid"],
        email=claims.get("email"),
        role=claims.get("role", "admin"),
    )
