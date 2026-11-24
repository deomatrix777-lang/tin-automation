from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth import AdminUser, require_admin
from app.config import get_settings
from app.registrations_api import router as registrations_router
from app.whatsapp.router import router as whatsapp_router

settings = get_settings()

app = FastAPI(title="SL TIN Automation API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)


app.include_router(whatsapp_router)
app.include_router(registrations_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/me")
def me(admin: AdminUser = Depends(require_admin)) -> dict[str, str | None]:
    return {"uid": admin.uid, "email": admin.email, "role": admin.role}
