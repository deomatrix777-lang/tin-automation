"""Google Drive access.

Uses Application Default Credentials with the drive.file scope, so the app can
only see and change files and folders it created itself. On a developer Mac:

    gcloud auth application-default login \
      --scopes=https://www.googleapis.com/auth/drive.file,https://www.googleapis.com/auth/cloud-platform
"""

from io import BytesIO
from typing import Protocol

FOLDER_MIME = "application/vnd.google-apps.folder"
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]


class DriveError(Exception):
    pass


class DriveClient(Protocol):
    def ensure_folder(self, name: str, parent_id: str | None) -> str:
        """Return the id of the folder `name` under `parent_id`, creating it if needed."""
        ...

    def upload(self, name: str, data: bytes, mime_type: str, parent_id: str) -> str:
        """Upload a file and return its id."""
        ...


def folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveClient:
    def __init__(self):
        import google.auth
        from googleapiclient.discovery import build

        credentials, _ = google.auth.default(scopes=DRIVE_SCOPES)
        self._files = build("drive", "v3", credentials=credentials, cache_discovery=False).files()

    def ensure_folder(self, name: str, parent_id: str | None) -> str:
        parent = parent_id or "root"
        query = (
            f"name = '{_quote(name)}' and mimeType = '{FOLDER_MIME}' "
            f"and '{_quote(parent)}' in parents and trashed = false"
        )
        try:
            found = self._files.list(q=query, fields="files(id)", spaces="drive", pageSize=1).execute()
            if found.get("files"):
                return found["files"][0]["id"]
            created = self._files.create(
                body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}, fields="id"
            ).execute()
            return created["id"]
        except Exception as err:  # googleapiclient raises HttpError and transport errors
            raise DriveError(f"Drive folder '{name}': {err}") from err

    def upload(self, name: str, data: bytes, mime_type: str, parent_id: str) -> str:
        from googleapiclient.http import MediaIoBaseUpload

        try:
            media = MediaIoBaseUpload(BytesIO(data), mimetype=mime_type or "application/octet-stream")
            created = self._files.create(
                body={"name": name, "parents": [parent_id]}, media_body=media, fields="id"
            ).execute()
            return created["id"]
        except Exception as err:
            raise DriveError(f"Drive upload '{name}': {err}") from err

    def download(self, file_id: str) -> bytes:
        from googleapiclient.http import MediaIoBaseDownload

        try:
            buffer = BytesIO()
            downloader = MediaIoBaseDownload(buffer, self._files.get_media(fileId=file_id))
            done = False
            while not done:
                _, done = downloader.next_chunk()
            return buffer.getvalue()
        except Exception as err:
            raise DriveError(f"Drive download {file_id}: {err}") from err
