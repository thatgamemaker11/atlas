"""ATLAS outbox: files ATLAS writes to workspace/outbox/ get delivered to Nate
after its reply, on whichever channel he used. Markdown/HTML are converted to
PDF first (headless Chrome). Sent files move to outbox/sent/."""

import html as htmllib
import mimetypes
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
OUTBOX = ROOT / "workspace" / "outbox"
SENT = OUTBOX / "sent"
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or "google-chrome"

CSS = """body{font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:11pt;line-height:1.45;
max-width:7in;margin:0.6in auto;color:#111}h1,h2,h3{line-height:1.2}h1{font-size:20pt}h2{font-size:15pt;
border-bottom:1px solid #ccc;padding-bottom:2px;margin-top:1.4em}h3{font-size:12pt}code,pre{background:#f4f4f4;
font-size:9.5pt}pre{padding:8px;white-space:pre-wrap}table{border-collapse:collapse}td,th{border:1px solid #ccc;
padding:4px 6px}a{color:#0645ad}"""


def to_pdf(src: Path, dest_dir: Path) -> Path:
    if src.suffix.lower() in (".md", ".markdown"):
        body = markdown.markdown(src.read_text(), extensions=["tables", "fenced_code", "sane_lists"])
        page = f"<!doctype html><meta charset=utf-8><title>{htmllib.escape(src.stem)}</title><style>{CSS}</style>{body}"
    else:
        page = src.read_text()
    html_file = dest_dir / (src.stem + ".html")
    html_file.write_text(page)
    pdf = dest_dir / (src.stem + ".pdf")
    profile = tempfile.mkdtemp(prefix="atlas-chrome-")
    try:
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={profile}",
                        "--no-pdf-header-footer", f"--print-to-pdf={pdf}", html_file.as_uri()],
                       capture_output=True, timeout=90, check=True)
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return pdf


def pending():
    if not OUTBOX.exists():
        return []
    return sorted((p for p in OUTBOX.iterdir() if p.is_file() and not p.name.startswith(".")),
                  key=lambda p: p.stat().st_mtime)


def deliver(send_file, log):
    """send_file(path, content_type) does the channel-specific upload. Returns count sent."""
    files = pending()
    if not files:
        return 0
    SENT.mkdir(parents=True, exist_ok=True)
    sent = 0
    with tempfile.TemporaryDirectory(prefix="atlas-outbox-") as tmp:
        for f in files:
            try:
                out = to_pdf(f, Path(tmp)) if f.suffix.lower() in (".md", ".markdown", ".html", ".htm") else f
                ctype = mimetypes.guess_type(out.name)[0] or "application/octet-stream"
                send_file(out, ctype)
                sent += 1
            except Exception as e:
                log.error("outbox: failed to send %s: %s", f.name, e)
                continue
            f.rename(SENT / f"{time.strftime('%Y%m%d-%H%M%S')}-{f.name}")
    return sent
