"""YouTube / Instagram links and video attachments -> transcript + frames.

ATLAS can't play video, so before Claude sees the message the bot runs
tools/video/watch.py (its own venv: yt-dlp, faster-whisper, ffmpeg). That
writes transcript.txt and a few JPEG frames under workspace/inbox/<day>/,
and note() tells Claude to Read them.
"""

import json
import logging
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / "workspace" / "inbox"
TOOL = ROOT / "tools" / "video"
PY = TOOL / ".venv" / "bin" / "python"
COOKIES = ROOT / "config" / "instagram_cookies.txt"
MAX_LINKS = 2
TIMEOUT = 15 * 60
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp"}

log = logging.getLogger("atlas.video")

LINK_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:"
    r"youtube\.com/(?:watch\?\S*v=|shorts/|live/)[\w-]+\S*"
    r"|youtu\.be/[\w-]+\S*"
    r"|instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+\S*"
    r")", re.I)


def links(text):
    seen = []
    for m in LINK_RE.findall(text or ""):
        url = m.rstrip(").,!?'\">")
        if url not in seen:
            seen.append(url)
    return seen[:MAX_LINKS]


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_EXT


def available():
    return PY.exists()


def process(src):
    """Run watch.py on a URL or local file. Returns (paths, title)."""
    day = INBOX / datetime.now().strftime("%Y-%m-%d")
    out = day / f"video-{datetime.now().strftime('%H%M%S')}"
    n = 1
    while out.exists():
        out = day / f"video-{datetime.now().strftime('%H%M%S')}-{n}"
        n += 1
    env = dict(os.environ, PATH=os.environ.get("PATH", "/usr/bin:/bin"),
               HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_PROGRESS_BARS="1")
    if COOKIES.exists():
        env["ATLAS_VIDEO_COOKIES"] = str(COOKIES)
    r = subprocess.run([str(PY), "-I", str(TOOL / "watch.py"), str(src), str(out)],
                       capture_output=True, text=True, timeout=TIMEOUT, env=env)
    if r.returncode != 0:
        err = [l for l in r.stderr.strip().splitlines() if l.strip()]
        msg = next((l for l in reversed(err) if "ERROR" in l), err[-1] if err else "unknown error")
        raise RuntimeError(re.sub(r"\s+", " ", msg)[:200])
    data = json.loads(r.stdout.strip().splitlines()[-1])
    return [Path(p) for p in data["files"]], data.get("title")


def from_text(text):
    """Process every video link in the message. Returns (results, errors) where
    results is a list of (label, paths)."""
    results, errors = [], []
    if not available():
        return results, errors
    for url in links(text):
        try:
            paths, title = process(url)
            results.append((title or url, paths))
            log.info("video link processed: %s (%d files)", url, len(paths))
        except Exception as e:
            log.error("video link failed: %s: %s", url, e)
            errors.append(f"{url}: {e}")
    return results, errors


def from_files(paths):
    """Video attachments: replace each with its transcript + frames."""
    out, results, errors = [], [], []
    for p in paths:
        if not (is_video(p) and available()):
            out.append(p)
            continue
        try:
            files, _ = process(p)
            results.append((p.name, files))
        except Exception as e:
            log.error("video file failed: %s: %s", p, e)
            errors.append(f"{p.name}: {e}")
            out.append(p)
    return out, results, errors


def wants_video(text, paths=()):
    return available() and (bool(links(text)) or any(is_video(p) for p in paths))


def build_prompt(text, paths=(), errors=()):
    """Prompt for a message with attachments (already saved) and/or video links."""
    import media
    paths, fres, ferr = from_files(list(paths))
    lres, lerr = from_text(text)
    prefix = note(fres + lres, ferr + lerr)
    if paths or errors:
        prefix = media.note(paths, errors) + prefix
    return prefix + (text or "(No message, just the attachment(s).)")


def note(results, errors=()):
    """Prompt prefix for processed videos (paths relative to the workspace)."""
    if not results and not errors:
        return ""
    ws = ROOT / "workspace"
    lines = ["[Nate sent a video. You can't play video, so the bot prepared it for you: "
             "transcript.txt has the title, description and what's said (with timestamps); "
             "the frame-*.jpg files are stills spread evenly through it, named by time. "
             "Read the transcript and look at the frames with the Read tool, then answer "
             "as someone who watched it. Don't mention this prep unless asked.]"]
    for label, paths in results:
        lines.append(f"Video: {label}")
        lines += [f"- {p.relative_to(ws)}" for p in paths]
    for e in errors:
        lines.append(f"(Couldn't get a video: {e}. Tell Nate briefly; for Instagram this "
                     "usually means it needs login cookies in config/instagram_cookies.txt.)")
    return "\n".join(lines) + "\n\n"
