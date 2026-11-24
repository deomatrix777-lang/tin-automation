"""Download files customers sent on WhatsApp.

WhatsApp gives us a media id. We ask the Graph API for a short-lived download
URL, then fetch the bytes with the same access token. Media ids stay valid for
about 30 days, so documents must be copied to Google Drive before then.
"""

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import Settings

MAX_MEDIA_BYTES = 20 * 1024 * 1024


class MediaDownloadError(Exception):
    pass


@dataclass(frozen=True)
class DownloadedMedia:
    data: bytes
    mime_type: str


class MediaDownloader(Protocol):
    async def download(self, media_id: str) -> DownloadedMedia: ...


class GraphMediaDownloader:
    def __init__(self, settings: Settings):
        self._base = f"https://graph.facebook.com/{settings.whatsapp_graph_version}"
        self._token = settings.whatsapp_access_token

    async def download(self, media_id: str) -> DownloadedMedia:
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        async with httpx.AsyncClient(timeout=30) as client:
            meta = await client.get(f"{self._base}/{media_id}", headers=headers)
            if meta.status_code != 200:
                raise MediaDownloadError(f"media lookup failed: HTTP {meta.status_code}")
            info = meta.json()
            if int(info.get("file_size", 0)) > MAX_MEDIA_BYTES:
                raise MediaDownloadError("file is larger than 20 MB")

            file = await client.get(info["url"], headers=headers)
            if file.status_code != 200:
                raise MediaDownloadError(f"media download failed: HTTP {file.status_code}")
            if len(file.content) > MAX_MEDIA_BYTES:
                raise MediaDownloadError("file is larger than 20 MB")
        return DownloadedMedia(data=file.content, mime_type=info.get("mime_type", ""))
