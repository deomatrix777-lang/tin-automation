"""Run on a staff member's computer, from the backend folder:

    .venv/bin/python -m app.ird prepare TIN-2026-0001
        Opens Chrome on the IRD registration form. You type the CAPTCHA and
        click Next; the form is then filled in and the documents attached.
        You check it, authorise in the dashboard, and submit it yourself.

    .venv/bin/python -m app.ird learn --type "INDIVIDUAL LOCAL" --places --gn
        Read-only. After you pass the CAPTCHA, records every field (including
        hidden pop-ups), the buttons and upload boxes, fields that appear after
        a Yes answer, and the IRD's province / district / DS / GN lists, into
        app/ird/knowledge/. Nothing is typed, pressed or saved.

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
from pathlib import Path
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


KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"


async def _learn(args) -> int:
    from app.ird.learn import learn_form, save

    portal = await PlaywrightPortal.launch()
    try:
        opened = await portal.open_registration(args.type)
        if opened.status != "filled":
            print(f"Could not choose {args.type}: {opened.detail}", file=sys.stderr)
            return 1
        print("In the browser: type the CAPTCHA and click Next. Then wait; do not type in the form.")
        await portal.wait_for_form()
        knowledge = await learn_form(portal, args.type, places=args.places, with_gn=args.gn)
    finally:
        await portal.close()
    KNOWLEDGE_DIR.mkdir(exist_ok=True)
    name = args.type.lower().replace(" ", "_")
    if "places" in knowledge:
        save(knowledge.pop("places"), str(KNOWLEDGE_DIR / "places.json"))
        print(f"Saved place lists to {KNOWLEDGE_DIR / 'places.json'}")
    (KNOWLEDGE_DIR / "raw").mkdir(exist_ok=True)
    raw = KNOWLEDGE_DIR / "raw" / f"{name}.json"
    save(knowledge, str(raw))
    print(f"Saved {len(knowledge['controls'])} controls to {raw}")
    return 0


async def _rehearse(args) -> int:
    from dataclasses import asdict

    from app.ird.rehearsal import rehearse

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    portal = await PlaywrightPortal.launch()
    try:
        results = await rehearse(portal, args.type, out)
        print("\nRehearsal results (nothing was submitted):")
        for r in results:
            print(f"  {r.status:9} {r.label}{f' ({r.section})' if r.section else ''}: {r.value or ''} {r.detail}".rstrip())
        (out / f"rehearsal_{args.type.lower()}.json").write_text(
            json.dumps([asdict(r) for r in results], indent=2))
        print("\nLook at the form in the browser, then close it. Do not press Next.")
        await portal.wait_until_closed()
    finally:
        await portal.close()
    return 0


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
    lrn = sub.add_parser("learn", help="record how the form works (read-only)")
    lrn.add_argument("--type", required=True, help='IRD registration type, e.g. "INDIVIDUAL LOCAL"')
    lrn.add_argument("--places", action="store_true", help="also read the province/district/DS lists")
    lrn.add_argument("--gn", action="store_true", help="with --places, also read every GN division list")
    reh = sub.add_parser("rehearse", help="fill the live form with sample data, never submit")
    reh.add_argument("--type", required=True, choices=["INDIVIDUAL", "PRIVATE_LIMITED_COMPANY", "PARTNERSHIP"])
    reh.add_argument("--out", default=".", help="folder for the screenshot and report")
    args = parser.parse_args(argv)
    if args.command == "learn":
        return asyncio.run(_learn(args))
    if args.command == "rehearse":
        return asyncio.run(_rehearse(args))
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
