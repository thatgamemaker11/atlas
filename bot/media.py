"""Incoming photos/files from Telegram or iMessage.

Files are saved under workspace/inbox/YYYY-MM-DD/ and made Claude-readable:
HEIC/HEIF photos -> JPEG, large images shrunk, .docx -> .txt next to it.
Returns a short note listing the files, which is prepended to the prompt.
"""

import re
import subprocess
import urllib.request
import zipfile
import html
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / "workspace" / "inbox"
MAX_BYTES = 25 * 1024 * 1024
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
       "image/heic": ".heic", "image/heif": ".heif", "application/pdf": ".pdf", "text/plain": ".txt",
       "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx"}


def download(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "ATLAS/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("file is larger than 25 MB")
    return data


def save(data, filename=None, mime=None):
    day = INBOX / datetime.now().strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.\- ]+", "_", Path(filename or "").name).strip() or "file"
    if not Path(name).suffix and mime in EXT:
        name += EXT[mime]
    path = day / name
    n = 1
    while path.exists():
        path = day / f"{Path(name).stem}-{n}{Path(name).suffix}"
        n += 1
    path.write_bytes(data)
    return path


def readable(path):
    """Make a saved file Claude-readable. Returns the path Claude should open."""
    suf = path.suffix.lower()
    if suf in (".heic", ".heif"):
        jpg = path.with_suffix(".jpg")
        subprocess.run(["node", str(ROOT / "tools" / "heic2jpg.js"), str(path), str(jpg)],
                       check=True, capture_output=True, timeout=120)
        path = jpg
        suf = ".jpg"
    if suf in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            from PIL import Image  # shrink big phone photos (Claude downsizes anyway)
            with Image.open(path) as im:
                if max(im.size) > 2000:
                    im.thumbnail((2000, 2000))
                    im.convert("RGB").save(path.with_suffix(".jpg"), quality=85)
                    path = path.with_suffix(".jpg")
        except Exception:
            pass
    if suf == ".docx":
        x = zipfile.ZipFile(path).read("word/document.xml").decode()
        paras = ["".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", p, re.S))
                 for p in re.findall(r"<w:p[ >].*?</w:p>", x, re.S)]
        txt = path.with_suffix(".txt")
        txt.write_text(html.unescape("\n".join(paras)))
        path = txt
    return path


def note(paths, errors=()):
    """Prompt prefix describing the attachments (paths relative to the workspace)."""
    ws = ROOT / "workspace"
    lines = [f"- {p.relative_to(ws)}" for p in paths]
    lines += [f"- (couldn't save one file: {e})" for e in errors]
    return ("[Nate attached " + ("a file" if len(lines) == 1 else f"{len(lines)} files")
            + ". Open them with the Read tool:]\n" + "\n".join(lines) + "\n\n")
