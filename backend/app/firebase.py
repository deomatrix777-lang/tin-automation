"""Firebase Admin SDK setup.

Credentials come from Application Default Credentials (ADC). On a developer Mac,
create them once with `gcloud auth application-default login`. In production,
the server's attached service account provides them. No key files are stored
in this repository.
"""

import firebase_admin
from firebase_admin import firestore

from app.config import get_settings


def get_app() -> firebase_admin.App:
    try:
        return firebase_admin.get_app()
    except ValueError:
        settings = get_settings()
        return firebase_admin.initialize_app(options={"projectId": settings.firebase_project_id})


def get_db():
    return firestore.client(app=get_app())
