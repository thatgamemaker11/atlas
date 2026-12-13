#!/usr/bin/env python3
"""ATLAS iMessage bridge (via Linq).

`linq webhooks listen --forward-to http://127.0.0.1:8787/linq` (its own
systemd service) verifies Linq's signatures and forwards incoming-message
events here. This server only listens on localhost, only accepts messages
from the allowed phone numbers, runs ATLAS (same headless Claude setup as
the Telegram bot) and replies over iMessage.
"""

import json
import logging
import queue
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import atlas_bot as core  # shared config + run_claude

PORT = 8787
STATE_FILE = core.ROOT / "state" / "linq_sessions.json"
API = "https://api.linqapp.com/api/partner/v3"
MSG_LIMIT = 3000

log = logging.getLogger("atlas-linq")
ALLOWED = {n.strip() for n in core.CFG.get("ATLAS_LINQ_ALLOWED_NUMBERS", "").split(",") if n.strip()}


def linq_token():
    if core.CFG.get("ATLAS_LINQ_TOKEN"):
        return core.CFG["ATLAS_LINQ_TOKEN"]
    cfg = json.loads((Path.home() / ".linq" / "config.json").read_text())
    return cfg["profiles"][cfg.get("profile", "default")]["token"]


def linq(method, path, body=None):
    req = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {linq_token()}", "Content-Type": "application/json",
                 "User-Agent": "ATLAS/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def send(chat_id, text, raise_errors=False):
    text = text.strip() or "(empty reply)"
    for i in range(0, len(text), MSG_LIMIT):
        try:
            linq("POST", f"/chats/{chat_id}/messages",
                 {"message": {"parts": [{"type": "text", "value": text[i:i + MSG_LIMIT]}]}})
        except Exception as e:
            if raise_errors:
                raise
            log.error("send failed: %s", e)


def upload(path, content_type, send_as=None):
    """Pre-upload a file to Linq; returns attachment_id."""
    path = Path(path)
    data = path.read_bytes()
    meta = linq("POST", "/attachments",
                {"filename": send_as or path.name, "content_type": content_type, "size_bytes": len(data)})
    headers = meta.get("required_headers") or {"Content-Type": content_type}
    req = urllib.request.Request(meta["upload_url"], data=data, method="PUT", headers=headers)
    urllib.request.urlopen(req, timeout=60).read()
    return meta.get("attachment_id") or meta["id"]


def send_file(chat_id, path, content_type):
    att = upload(path, content_type)
    linq("POST", f"/chats/{chat_id}/messages", {"message": {"parts": [{"type": "media", "attachment_id": att}]}})


def remember_chat(number, chat_id):
    """Record Nate's chat id so scheduled jobs can text him first."""
    f = core.ROOT / "state" / "linq_chats.json"
    try:
        chats = json.loads(f.read_text())
    except Exception:
        chats = {}
    if chats.get(number) != chat_id:
        chats[number] = chat_id
        f.write_text(json.dumps(chats, indent=2))


def keep_typing(chat_id, stop):
    while not stop.is_set():
        try:
            linq("POST", f"/chats/{chat_id}/typing")
        except Exception:
            pass
        stop.wait(20)
    try:
        linq("DELETE", f"/chats/{chat_id}/typing")
    except Exception:
        pass


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)


def message_text(data):
    if data.get("body"):
        return data["body"]
    parts = data.get("parts") or (data.get("message") or {}).get("parts") or []
    return "\n".join(p.get("value", "") for p in parts if p.get("type") == "text")


def media_parts(data):
    parts = data.get("parts") or (data.get("message") or {}).get("parts") or []
    return [p for p in parts if p.get("type") == "media" and p.get("url")]


def fetch_media(parts):
    import media
    paths, errors = [], []
    for p in parts:
        try:
            data = media.download(p["url"])
            paths.append(media.readable(media.save(data, p.get("filename"), p.get("mime_type"))))
        except Exception as e:
            log.error("iMessage attachment download failed: %s", e)
            errors.append(str(e)[:120])
    return paths, errors


def handle(events, state):
    """events: one or more inbound messages from the same sender, merged
    (iMessage often sends several photos as separate messages)."""
    datas = [e.get("data") or {} for e in events]
    datas = [d for d in datas if d.get("direction") == "inbound"]
    if not datas:
        return
    data = datas[0]
    sender = (data.get("sender_handle") or {}).get("handle")
    chat_id = (data.get("chat") or {}).get("id")
    if sender not in ALLOWED or not chat_id:
        log.warning("ignored message from %s", sender)
        return
    remember_chat(sender, chat_id)
    text = "\n".join(t for t in (message_text(d).strip() for d in datas) if t)
    parts = [p for d in datas for p in media_parts(d)]
    if not text and not parts:
        send(chat_id, "I can't read that kind of message yet.")
        return

    low = text.lower()
    if low in ("/new", "new chat"):
        state.pop(chat_id, None)
        save_state(state)
        send(chat_id, "Started a fresh conversation.")
        return
    if low in ("/help", "/start"):
        send(chat_id, "ATLAS here. Just text me.\n/opus <message> - use the bigger model\n"
                      "/admin <message> - shell access mode (no email/web)\n/admin new - fresh admin session\n"
                      "/scholar <message> - scholarship agent (find, track, draft)\n"
                      "/new - fresh conversation")
        return
    if low.startswith("/scholar"):
        rest = text[len("/scholar"):].strip()
        if not rest and not parts:
            send(chat_id, "Usage: /scholar <message>, e.g. /scholar draft ASME, /scholar my GPA is 3.6, /scholar new")
            return
        try:
            import scholar
            paths = fetch_media(parts)[0] if parts else []
            scholar.enqueue(rest, {"kind": "imessage", "chat": chat_id}, paths)
            send(chat_id, "Sent to the scholar agent. It'll text you back when it's done.")
        except Exception as e:
            log.exception("scholar hand-off failed")
            send(chat_id, f"Couldn't reach the scholar agent: {str(e)[:300]}")
        return
    key = chat_id
    admin, text = core.parse_admin(text)
    if admin:
        key = f"{chat_id}:admin"
        if text.lower() in ("", "new", "/new"):
            state.pop(key, None)
            save_state(state)
            send(chat_id, "Fresh admin session. Send /admin <what you want set up>.")
            return
    low = text.lower()
    model = None
    if low.startswith("/opus"):
        model, text = "opus", text[5:].strip()
        if not text:
            send(chat_id, "Usage: /opus <your message>")
            return

    stop = threading.Event()
    threading.Thread(target=keep_typing, args=(chat_id, stop), daemon=True).start()
    try:
        import video
        paths, errors = fetch_media(parts) if parts else ([], [])
        if video.wants_video(text, paths):
            send(chat_id, "Watching it, give me a minute...")
        if parts or video.links(text):
            text = video.build_prompt(text, paths, errors)
        try:
            reply, sid = core.run_claude(text, state.get(key), model, admin)
        except RuntimeError as e:
            if state.get(key):
                log.warning("resume failed (%s); starting new session", e)
                reply, sid = core.run_claude(text, None, model, admin)
            else:
                raise
        if sid:
            state[key] = sid
            save_state(state)
        stop.set()
        send(chat_id, reply)
        import outbox
        outbox.deliver(lambda p, ctype: send_file(chat_id, p, ctype), log)
    except Exception as e:
        log.exception("turn failed")
        stop.set()
        send(chat_id, f"Error: {str(e)[:500]}")
    finally:
        stop.set()


JOBS: "queue.Queue[dict]" = queue.Queue()
SEEN: deque = deque(maxlen=500)


def worker():
    state = load_state()
    while True:
        batch = [JOBS.get()]
        # Wait briefly for follow-up messages (several photos, or a photo then
        # "list this on depop") and handle them as one request: 4 s after the
        # first message, extended 3 s per new one, never more than 15 s total.
        t0 = time.time()
        deadline = t0 + 4
        while time.time() < deadline:
            try:
                batch.append(JOBS.get(timeout=max(0.1, deadline - time.time())))
                deadline = min(time.time() + 3, t0 + 15)
            except queue.Empty:
                break
        try:
            handle(batch, state)
        except Exception:
            log.exception("handler crashed")


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path.split("?")[0] != "/linq":
            self.send_response(404)
            self.end_headers()
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(200)
        self.end_headers()
        try:
            event = json.loads(body)
        except json.JSONDecodeError:
            return
        if event.get("event_type") != "message.received":
            return
        msg_id = (event.get("data") or {}).get("id") or event.get("event_id")
        if msg_id in SEEN:  # relay retries can deliver twice
            return
        SEEN.append(msg_id)
        JOBS.put(event)

    def log_message(self, *args):
        pass


def main():
    if not ALLOWED:
        raise SystemExit("Set ATLAS_LINQ_ALLOWED_NUMBERS in config/atlas.env")
    linq_token()  # fail fast if not logged in
    threading.Thread(target=worker, daemon=True).start()
    log.info("ATLAS iMessage bridge on 127.0.0.1:%d; allowed: %s", PORT, sorted(ALLOWED))
    ThreadingHTTPServer(("127.0.0.1", PORT), Hook).serve_forever()


if __name__ == "__main__":
    main()
