"""Run on a staff member's computer, from the backend folder:

    .venv/bin/python -m app.ird prepare TIN-2026-0001
        Opens Chrome on the IRD registration form. You type the CAPTCHA and
        click Next; the form is then filled in and the documents attached.
        You check it, authorise in the dashboard, and submit it yourself.

    .venv/bin/python -m app.ird inspect --type "INDIVIDUAL LOCAL" --out form.json
        Read-only. After you pass the CAPTCHA, saves every label, input and
        dropdown option on the form to form.json, to check the field names
        and dropdown lists this automation relies on. Nothing is filled in.
"""

import argparse
import asyncio
import getpass
import json
import logging
import sys
from typing import Any

from app.config import get_settings
from app.domain.status import Actor
from app.firebase import get_db
from app.ird.portal import PlaywrightPortal
from app.ird.runner import IrdPreparation, RunError
from app.storage.firestore_store import FirestoreStore
from app.whatsapp.media import GraphMediaDownloader


class StoredDocuments:
    """Files from the customer's Drive folder, or from WhatsApp if not filed yet."""

    def __init__(self, settings):
        self.settings = settings
        self._drive = None

    async def fetch(self, document: dict[str, Any]) -> tuple[bytes, str]:
        if document.get("drive_file_id") and self.settings.google_drive_enabled:
            if self._drive is None:
                from app.drive.client import GoogleDriveClient

                self._drive = GoogleDriveClient()
            data = await asyncio.to_thread(self._drive.download, document["drive_file_id"])
            return data, document.get("mime_type") or "application/octet-stream"
        media = await GraphMediaDownloader(self.settings).download(document["whatsapp_media_id"])
        return media.data, media.mime_type or document.get("mime_type", "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ird", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="fill in the IRD form for one registration")
    prep.add_argument("reference", help="for example TIN-2026-0001")
    insp = sub.add_parser("inspect", help="list the form's fields and options (read-only)")
    insp.add_argument("reference", nargs="?", help="use this registration's type")
    insp.add_argument("--type", help='IRD registration type, e.g. "INDIVIDUAL LOCAL"')
    insp.add_argument("--out", default="ird_form.json")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    settings = get_settings()
    store = FirestoreStore(get_db())
    drive = None
    if settings.google_drive_enabled:
        from app.drive.client import GoogleDriveClient

        drive = GoogleDriveClient()
    runner = IrdPreparation(
        store=store,
        files=StoredDocuments(settings),
        open_portal=PlaywrightPortal.launch,
        actor=Actor("system", f"ird-automation:{getpass.getuser()}"),
        drive=drive,
    )
    try:
        if args.command == "prepare":
            asyncio.run(runner.prepare(args.reference))
        else:
            if not args.reference and not args.type:
                parser.error("give a reference or --type")
            fields = asyncio.run(runner.inspect(args.reference, args.type))
            with open(args.out, "w") as f:
                json.dump(fields, f, indent=2, ensure_ascii=False)
            print(f"Saved {len(fields)} form rows to {args.out}")
    except RunError as err:
        print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
