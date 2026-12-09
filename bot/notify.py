"""Send ATLAS-initiated messages to Nate: iMessage (Linq) first, Telegram as fallback."""

import json
import urllib.request
from pathlib import Path

import atlas_bot as core
import linq_bot

CHATS_FILE = core.ROOT / "state" / "linq_chats.json"  # phone number -> Linq chat id


def nate_number():
    return sorted(linq_bot.ALLOWED)[0]


def linq_chat_id():
    try:
        return json.loads(CHATS_FILE.read_text()).get(nate_number())
    except Exception:
        return None


def linq_upload(path):
    """Linq has no markdown type, so .md goes as .txt."""
    path = Path(path)
    if path.suffix == ".md":
        return linq_bot.upload(path, "text/plain", send_as=path.stem + ".txt")
    import mimetypes
    return linq_bot.upload(path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")


def via_imessage(text, attach=None):
    chat = linq_chat_id()
    if not chat:
        raise RuntimeError("no Linq chat id recorded for Nate yet")
    linq_bot.send(chat, text, raise_errors=True)
    if attach:
        att = linq_upload(attach)
        linq_bot.linq("POST", f"/chats/{chat}/messages",
                      {"message": {"parts": [{"type": "media", "attachment_id": att}]}})


def via_telegram(text, attach=None):
    chat = sorted(core.ALLOWED)[0]  # private chat id == user id
    core.send(chat, text)
    if attach:
        core.send_document(chat, attach)


def notify(text, attach=None):
    """Returns the channel used."""
    try:
        via_imessage(text, attach)
        return "imessage"
    except Exception as e:
        core.log.warning("iMessage notify failed (%s); falling back to Telegram", e)
        via_telegram(f"[iMessage failed, sent here instead]\n{text}", attach)
        return "telegram"
