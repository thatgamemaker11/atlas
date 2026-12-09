#!/usr/bin/env python3
"""Stdio MCP server giving normal ATLAS scoped GitHub access (Nate, 2026-12-08).

Read: repos (incl. private), files, code search, issues, PRs, commits, branches.
Write: create/edit/comment issues, create branches, commit a single file.
Never: delete anything, force-push, repo settings/visibility, Actions workflow
files. The token comes from `gh auth token` and never leaves this process.
Stdlib only."""
import base64
import os
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

GH = os.environ.get("ATLAS_GH", "gh")  # GitHub CLI, already logged in
API = "https://api.github.com"
MAX_OUT = 60_000
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_token = None


def token():
    global _token
    if _token is None:
        _token = subprocess.run([GH, "auth", "token"], capture_output=True, text=True,
                                timeout=20).stdout.strip()
        if not _token:
            raise RuntimeError("GitHub isn't logged in on the Mac Mini (ask Nate to redo /admin GitHub login)")
    return _token


def api(method, path, body=None, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", f"Bearer {token()}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "atlas-github-tool")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            return json.loads(data) if data else {}
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError(f"GitHub {e.code}: {msg}") from None


def repo(a):
    r = a.get("repo", "")
    if not REPO_RE.match(r):
        raise ValueError("repo must look like owner/name")
    return r


def q(path):
    path = path.strip("/")
    if ".." in path.split("/"):
        raise ValueError("bad path")
    return urllib.parse.quote(path)


def slim(items, keys):
    return [{k: i.get(k) for k in keys} for i in items]


# ---------- read ----------

def list_repos(a):
    rs = api("GET", "/user/repos", params={"per_page": 100, "sort": "updated",
                                            "affiliation": "owner,collaborator,organization_member"})
    return [{"repo": r["full_name"], "private": r["private"], "description": r["description"],
             "default_branch": r["default_branch"], "updated": r["updated_at"]} for r in rs]


def read_file(a):
    params = {"ref": a["ref"]} if a.get("ref") else None
    d = api("GET", f"/repos/{repo(a)}/contents/{q(a.get('path', ''))}", params=params)
    if isinstance(d, list):
        return [{"name": i["name"], "type": i["type"], "path": i["path"], "size": i["size"]} for i in d]
    if d.get("encoding") == "base64":
        raw = base64.b64decode(d["content"])
        try:
            text = raw.decode()
        except UnicodeDecodeError:
            return f"[binary file, {len(raw)} bytes]"
        return {"path": d["path"], "sha": d["sha"], "content": text}
    return {"path": d.get("path"), "note": "file too large for the contents API", "download_url": d.get("download_url")}


def search_code(a):
    qs = a["query"] + (f" repo:{repo(a)}" if a.get("repo") else " user:@me")
    r = api("GET", "/search/code", params={"q": qs, "per_page": 30})
    return [{"repo": i["repository"]["full_name"], "path": i["path"]} for i in r.get("items", [])]


def list_issues(a):
    st = a.get("state", "open")
    r = api("GET", f"/repos/{repo(a)}/issues", params={"state": st, "per_page": 50})
    return [{"number": i["number"], "title": i["title"], "state": i["state"],
             "is_pr": "pull_request" in i, "labels": [l["name"] for l in i["labels"]],
             "updated": i["updated_at"]} for i in r]


def get_issue(a):
    n = int(a["number"])
    i = api("GET", f"/repos/{repo(a)}/issues/{n}")
    cs = api("GET", f"/repos/{repo(a)}/issues/{n}/comments", params={"per_page": 100})
    return {"number": n, "title": i["title"], "state": i["state"], "author": i["user"]["login"],
            "body": i["body"], "comments": [{"author": c["user"]["login"], "body": c["body"],
                                             "at": c["created_at"]} for c in cs]}


def list_pulls(a):
    r = api("GET", f"/repos/{repo(a)}/pulls", params={"state": a.get("state", "open"), "per_page": 50})
    return [{"number": p["number"], "title": p["title"], "state": p["state"],
             "head": p["head"]["ref"], "base": p["base"]["ref"]} for p in r]


def get_pull(a):
    n = int(a["number"])
    p = api("GET", f"/repos/{repo(a)}/pulls/{n}")
    files = api("GET", f"/repos/{repo(a)}/pulls/{n}/files", params={"per_page": 100})
    return {"number": n, "title": p["title"], "state": p["state"], "body": p["body"],
            "head": p["head"]["ref"], "base": p["base"]["ref"],
            "files": [{"file": f["filename"], "status": f["status"], "patch": (f.get("patch") or "")[:4000]}
                      for f in files]}


def list_commits(a):
    params = {"per_page": min(int(a.get("limit", 20)), 100)}
    if a.get("branch"):
        params["sha"] = a["branch"]
    if a.get("path"):
        params["path"] = a["path"]
    r = api("GET", f"/repos/{repo(a)}/commits", params=params)
    return [{"sha": c["sha"][:10], "message": c["commit"]["message"][:200],
             "author": c["commit"]["author"]["name"], "date": c["commit"]["author"]["date"]} for c in r]


def list_branches(a):
    return [b["name"] for b in api("GET", f"/repos/{repo(a)}/branches", params={"per_page": 100})]


# ---------- write ----------

def create_issue(a):
    body = {"title": a["title"], "body": a.get("body", "")}
    if a.get("labels"):
        body["labels"] = a["labels"]
    i = api("POST", f"/repos/{repo(a)}/issues", body)
    return f"Created issue #{i['number']}: {i['html_url']}"


def update_issue(a):
    body = {k: a[k] for k in ("title", "body", "state", "labels") if k in a}
    if body.get("state") not in (None, "open", "closed"):
        raise ValueError("state must be open or closed")
    i = api("PATCH", f"/repos/{repo(a)}/issues/{int(a['number'])}", body)
    return f"Updated #{i['number']} ({i['state']}): {i['html_url']}"


def comment_issue(a):
    c = api("POST", f"/repos/{repo(a)}/issues/{int(a['number'])}/comments", {"body": a["body"]})
    return f"Commented: {c['html_url']}"


def create_branch(a):
    r = repo(a)
    src = a.get("from_branch") or api("GET", f"/repos/{r}")["default_branch"]
    sha = api("GET", f"/repos/{r}/git/ref/heads/{q(src)}")["object"]["sha"]
    api("POST", f"/repos/{r}/git/refs", {"ref": f"refs/heads/{a['branch']}", "sha": sha})
    return f"Created branch {a['branch']} from {src}"


def commit_file(a):
    r, path = repo(a), a["path"].strip("/")
    low = path.lower()
    if low.startswith(".github/workflows") or low.startswith(".github/actions"):
        raise ValueError("editing GitHub Actions files is blocked (Nate can do that himself)")
    branch = a.get("branch") or api("GET", f"/repos/{r}")["default_branch"]
    body = {"message": a["message"], "branch": branch,
            "content": base64.b64encode(a["content"].encode()).decode()}
    try:
        cur = api("GET", f"/repos/{r}/contents/{q(path)}", params={"ref": branch})
        if isinstance(cur, dict) and cur.get("sha"):
            body["sha"] = cur["sha"]
    except RuntimeError as e:
        if "404" not in str(e):
            raise
    res = api("PUT", f"/repos/{r}/contents/{q(path)}", body)
    c = res["commit"]
    return f"Committed {path} to {branch} ({'updated' if 'sha' in body else 'new file'}): {c['html_url']}"


S = lambda **p: {"type": "object", "properties": {k: ({"type": v} if isinstance(v, str) else v)
                                                   for k, v in p.items()}}
R = {"repo": "string"}


def tool(name, fn, desc, required, **props):
    sch = S(**props)
    sch["required"] = required
    return name, fn, {"name": name, "description": desc, "inputSchema": sch}


SPEC = [
    tool("list_repos", list_repos, "List Nate's GitHub repos (incl. private), most recently updated first.", []),
    tool("read_file", read_file, "Read a file, or list a directory if path is a folder ('' = repo root).",
         ["repo"], **R, path="string", ref="string"),
    tool("search_code", search_code, "Search code in Nate's repos (or one repo).", ["query"], query="string", **R),
    tool("list_issues", list_issues, "List issues (state open/closed/all).", ["repo"], **R, state="string"),
    tool("get_issue", get_issue, "Get an issue or PR conversation with comments.", ["repo", "number"], **R, number="integer"),
    tool("list_pulls", list_pulls, "List pull requests.", ["repo"], **R, state="string"),
    tool("get_pull", get_pull, "Get a pull request with changed files and patches.", ["repo", "number"], **R, number="integer"),
    tool("list_commits", list_commits, "List recent commits.", ["repo"], **R, branch="string", path="string", limit="integer"),
    tool("list_branches", list_branches, "List branches.", ["repo"], **R),
    tool("create_issue", create_issue, "Create an issue.", ["repo", "title"], **R, title="string", body="string",
         labels={"type": "array", "items": {"type": "string"}}),
    tool("update_issue", update_issue, "Edit an issue's title/body/labels or open/close it.", ["repo", "number"], **R,
         number="integer", title="string", body="string", state="string",
         labels={"type": "array", "items": {"type": "string"}}),
    tool("comment_issue", comment_issue, "Comment on an issue or PR.", ["repo", "number", "body"], **R,
         number="integer", body="string"),
    tool("create_branch", create_branch, "Create a new branch (from default branch unless from_branch given).",
         ["repo", "branch"], **R, branch="string", from_branch="string"),
    tool("commit_file", commit_file, "Create or replace ONE file with the given full content and commit it "
         "(default branch unless branch given). Content replaces the whole file. Can't touch .github/workflows.",
         ["repo", "path", "content", "message"], **R, path="string", content="string", message="string", branch="string"),
]
HANDLERS = {n: f for n, f, _ in SPEC}
TOOLS = [t for _, _, t in SPEC]


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "atlas_github", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params", {})
        try:
            out = HANDLERS[p["name"]](p.get("arguments") or {})
            text = out if isinstance(out, str) else json.dumps(out, indent=1)
            if len(text) > MAX_OUT:
                text = text[:MAX_OUT] + "\n[truncated]"
            err = False
        except Exception as e:
            text, err = f"Error: {e}", True
        if _token and _token in text:
            text = text.replace(_token, "[redacted]")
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
