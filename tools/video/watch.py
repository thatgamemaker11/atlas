"""Turn a video (YouTube/Instagram link or a local file) into things Claude can read.

Usage: watch.py <url-or-file> <outdir>
Writes <outdir>/transcript.txt (metadata + transcript) and <outdir>/frame-NN-MmSSs.jpg,
then prints a JSON object {"files": [...], "title": ..., "duration": ...} on stdout.

Runs from tools/video/.venv (yt-dlp, faster-whisper, imageio-ffmpeg). Config via env:
  ATLAS_WHISPER_MODEL  faster-whisper model name (default: small under 3 min, else base)
  ATLAS_VIDEO_COOKIES  Netscape cookies file for Instagram (optional)
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
MAX_TRANSCRIBE = 20 * 60      # seconds of audio fed to whisper
MAX_DOWNLOAD = 2 * 60 * 60    # longer videos: captions + metadata only, no frames
# small is noticeably more accurate but ~3x slower on this CPU: use it for
# short clips (reels, shorts) and base for long videos. Env var overrides both.
WHISPER_MODEL = os.environ.get("ATLAS_WHISPER_MODEL")
MODELS_DIR = Path(__file__).resolve().parent / "models"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def ts(sec):
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m{sec % 60:02d}s" if sec >= 3600 else f"{sec // 60}m{sec % 60:02d}s"


def vtt_to_text(path):
    """Captions file -> plain text, dropping timing lines and YouTube's rolling repeats."""
    out, last = [], None
    for line in Path(path).read_text(errors="replace").splitlines():
        line = re.sub(r"<[^>]+>", "", line).strip()
        if (not line or line == "WEBVTT" or "-->" in line or line.isdigit()
                or re.match(r"^(Kind|Language|NOTE|STYLE)\b", line)):
            continue
        if line != last:
            out.append(line)
        last = line
    # rolling auto-captions repeat each line twice in a row across cues
    dedup = [l for i, l in enumerate(out) if i == 0 or l != out[i - 1]]
    return "\n".join(dedup)


def fetch(url, outdir):
    import yt_dlp
    opts = {
        "outtmpl": str(outdir / "video.%(ext)s"),
        "format": "b[height<=480][ext=mp4]/bv*[height<=480]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "ffmpeg_location": FFMPEG,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["en", "en-US", "en-orig"],
        "subtitlesformat": "vtt",
        "noplaylist": True,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "js_runtimes": {"node": {}},
    }
    cookies = os.environ.get("ATLAS_VIDEO_COOKIES")
    if cookies and Path(cookies).is_file():
        opts["cookiefile"] = cookies
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
        if (info.get("duration") or 0) > MAX_DOWNLOAD:
            y.params["skip_download"] = True
        y.process_ie_result(info, download=True)
    video = next((p for p in outdir.glob("video.*") if p.suffix in (".mp4", ".webm", ".mkv", ".mov")), None)
    subs = next(iter(sorted(outdir.glob("video*.vtt"))), None)
    return info, video, subs


def duration_of(video):
    r = subprocess.run([FFMPEG, "-i", str(video)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0


def frames(video, duration, outdir):
    n = 8 if duration <= 90 else 12 if duration <= 600 else 16
    paths = []
    for i in range(n):
        t = duration * (i + 0.5) / n
        p = outdir / f"frame-{i + 1:02d}-{ts(t)}.jpg"
        subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale='min(768,iw)':-2", "-q:v", "4", "-y", str(p)],
                       capture_output=True, timeout=60)
        if p.exists():
            paths.append(p)
    return paths


def transcribe(video, duration):
    name = WHISPER_MODEL or ("small" if duration <= 180 else "base")
    # Decode with ffmpeg into a float array ourselves: faster-whisper's own
    # decoder (PyAV) breaks on newer av releases.
    import numpy as np
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(video), "-t", str(MAX_TRANSCRIBE), "-vn",
                          "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         check=True, capture_output=True, timeout=300).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    if not audio.size:
        return "", "?", name
    from faster_whisper import WhisperModel
    model = WhisperModel(name, device="cpu", compute_type="int8", download_root=str(MODELS_DIR))
    segs, info = model.transcribe(audio, vad_filter=True)
    lines = [f"[{ts(s.start)}] {s.text.strip()}" for s in segs]
    return "\n".join(lines), info.language, name


def main():
    src, outdir = sys.argv[1], Path(sys.argv[2])
    outdir.mkdir(parents=True, exist_ok=True)
    local = Path(src).is_file()
    if local:
        info, video, subs = {"title": Path(src).name}, Path(src), None
    else:
        info, video, subs = fetch(src, outdir)
    duration = info.get("duration") or (duration_of(video) if video else 0)

    files, notes = [], []
    if subs:
        transcript, source = vtt_to_text(subs), "captions from the site"
    elif video:
        transcript, lang, name = transcribe(video, duration)
        source = f"speech-to-text (whisper {name}, language {lang})"
        if duration > MAX_TRANSCRIBE:
            notes.append(f"Only the first {MAX_TRANSCRIBE // 60} minutes were transcribed.")
    else:
        transcript, source = "", "none"
    if not transcript.strip():
        transcript = "(no speech found)"

    shots = frames(video, duration, outdir) if video and duration else []
    if not video:
        notes.append("Video was too long to download; no frames.")

    head = [f"Title: {info.get('title') or '?'}"]
    for k, label in (("uploader", "By"), ("webpage_url", "URL"), ("upload_date", "Uploaded")):
        if info.get(k):
            head.append(f"{label}: {info[k]}")
    head.append(f"Length: {ts(duration)}" if duration else "Length: ?")
    head.append(f"Transcript source: {source}")
    head += notes
    desc = (info.get("description") or "").strip()
    if desc:
        head.append("\nDescription:\n" + desc[:3000])
    t = outdir / "transcript.txt"
    t.write_text("\n".join(head) + "\n\nTranscript:\n" + transcript + "\n")
    files.append(t)
    files += shots

    for p in outdir.iterdir():  # keep only what Claude reads
        if p not in files and p.is_file():
            p.unlink()
    print(json.dumps({"files": [str(p) for p in files], "title": info.get("title"), "duration": duration}))


if __name__ == "__main__":
    main()
