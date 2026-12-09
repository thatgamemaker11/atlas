#!/usr/bin/env python3
"""Tiny stdio MCP server: lets normal ATLAS move/copy files (e.g. images) and
make folders, ONLY inside a few workspace folders. Never overwrites, never
deletes, refuses symlinks. Stdlib only. (Nate asked 2026-11-17.)"""
import json
import shutil
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent / "workspace"
ALLOWED_DIRS = ("inbox", "files", "depop", "profile", "scholarships", "notes", "outbox")
(WORKSPACE / "files").mkdir(exist_ok=True)


def resolve(p):
    raw = Path(p)
    path = raw if raw.is_absolute() else WORKSPACE / raw
    # reject symlinks anywhere along the given path
    cur = path
    while cur != cur.parent:
        if cur.is_symlink():
            raise ValueError(f"symlinks not allowed: {p}")
        cur = cur.parent
    path = path.resolve()
    for d in ALLOWED_DIRS:
        base = (WORKSPACE / d).resolve()
        if path == base or base in path.parents:
            return path, path == base
    raise ValueError(f"path must be inside workspace/{{{','.join(ALLOWED_DIRS)}}}: {p}")


def rel(p):
    return str(p.relative_to(WORKSPACE.resolve()))


def target_for(src, dst_arg):
    dst, _ = resolve(dst_arg)
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise ValueError(f"destination already exists (won't overwrite): {rel(dst)}")
    resolve(str(dst))
    if src.is_dir() and (dst == src or src in dst.parents):
        raise ValueError("can't move a folder into itself")
    return dst


def move_or_copy(args, copy):
    src, is_root = resolve(args["source"])
    if not src.exists():
        raise ValueError(f"source not found: {args['source']}")
    if is_root:
        raise ValueError("can't move/copy a top-level folder")
    dst = target_for(src, args["destination"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    if copy:
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
    else:
        shutil.move(str(src), str(dst))
    return f"{'Copied' if copy else 'Moved'} {rel(src)} -> {rel(dst)}"


def make_folder(args):
    path, _ = resolve(args["path"])
    path.mkdir(parents=True, exist_ok=True)
    return f"Folder ready: {rel(path)}"


DESC_PATHS = ("Paths are relative to the workspace (e.g. inbox/2026-11-17/photo1.jpg) and must be "
              "inside one of: " + ", ".join(ALLOWED_DIRS) + ". If destination is an existing folder "
              "the file keeps its name. Never overwrites.")
TOOLS = [
    {"name": "move_file", "description": "Move or rename a file or folder. " + DESC_PATHS,
     "inputSchema": {"type": "object", "properties": {"source": {"type": "string"}, "destination": {"type": "string"}},
                     "required": ["source", "destination"]}},
    {"name": "copy_file", "description": "Copy a file or folder. " + DESC_PATHS,
     "inputSchema": {"type": "object", "properties": {"source": {"type": "string"}, "destination": {"type": "string"}},
                     "required": ["source", "destination"]}},
    {"name": "make_folder", "description": "Create a folder (and parents). " + DESC_PATHS,
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
]
HANDLERS = {"move_file": lambda a: move_or_copy(a, False),
            "copy_file": lambda a: move_or_copy(a, True),
            "make_folder": make_folder}


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None  # notification
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "atlas_files", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params", {})
        try:
            text, err = HANDLERS[p["name"]](p.get("arguments") or {}), False
        except Exception as e:
            text, err = f"Error: {e}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle(json.loads(line))
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
