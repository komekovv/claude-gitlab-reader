#!/usr/bin/env python3
"""Read one GitLab merge request and write a review-ready Markdown file.

Part of a small, READ-ONLY Claude Code plugin. This script fetches a single
merge request from a self-hosted GitLab instance and writes a structured
Markdown document (default: .claude/MR.md) containing the MR metadata, its
description, commit list, per-file diffs, and human discussion. Claude then
reads that file and reviews the MR.

*** STRICTLY READ-ONLY ***
This script issues HTTP GET requests only. It never POSTs, PUTs, PATCHes, or
DELETEs, and therefore can never edit the MR description, post a comment,
approve, or merge. Those actions must be performed by a human in GitLab.

Configuration (environment variables only; no secret is ever written to disk):

    GITLAB_URL    Base URL, e.g. https://gitlab.mycompany.com
    GITLAB_TOKEN  Personal access token with the `read_api` scope

Usage:
    python gitlab_mr.py <MR-REFERENCE> [--max-diff <lines>] [--out <path>]

MR-REFERENCE accepts any of:
    https://gitlab.co/group/repo/-/merge_requests/7   (full URL)
    group/repo!7                                       (GitLab shorthand)
    group/repo 7                                       (space-separated)

Flags:
    --max-diff <lines>   Truncate each file's diff to this many lines
                         (default: 600) so Claude's context stays manageable.
    --out <path>         Output file (default: .claude/MR.md)
"""

import argparse
import os
import re
import sys
import urllib.parse

try:
    import requests
except ImportError:  # pragma: no cover
    sys.exit(
        "The 'requests' library is required. Install it with:\n"
        "    pip install -r requirements.txt"
    )


# --- Configuration -----------------------------------------------------------

def load_config():
    """Read GITLAB_URL and GITLAB_TOKEN, exiting with a clear message if unset."""
    url = os.environ.get("GITLAB_URL")
    token = os.environ.get("GITLAB_TOKEN")

    missing = []
    if not url:
        missing.append("GITLAB_URL")
    if not token:
        missing.append("GITLAB_TOKEN")
    if missing:
        names = " and ".join(missing)
        sys.exit(
            f"Error: missing environment variable(s): {names}.\n"
            "Set them before running, for example:\n"
            '    GITLAB_URL="https://gitlab.mycompany.com"\n'
            '    GITLAB_TOKEN="<your read_api token>"'
        )
    return url.rstrip("/"), token


class GitLabReadOnly:
    """A GitLab REST v4 client that can *only* perform GET requests.

    There is deliberately no post/put/delete method. Enforcing read-only at the
    client level makes it structurally impossible for this tool to mutate state.
    """

    def __init__(self, base_url, token):
        self.api = base_url + "/api/v4"
        self.session = requests.Session()
        self.session.headers.update({"PRIVATE-TOKEN": token})

    def get(self, path, params=None):
        url = self.api + path
        try:
            resp = self.session.get(url, params=params, timeout=30)
        except requests.RequestException as exc:
            sys.exit(f"Error: could not reach GitLab at {url}\n  {exc}")
        _raise_for_friendly_status(resp)
        return resp

    def get_paginated(self, path, params=None):
        """Yield all items across pages by following the X-Next-Page header."""
        params = dict(params or {})
        params.setdefault("per_page", 100)
        page = 1
        while page:
            params["page"] = page
            resp = self.get(path, params=params)
            for item in resp.json():
                yield item
            next_page = resp.headers.get("X-Next-Page", "")
            page = int(next_page) if next_page.strip() else None


def _raise_for_friendly_status(resp):
    """Translate common HTTP errors into actionable, human-readable messages."""
    if resp.status_code == 401:
        sys.exit(
            "Error 401: authentication failed. Your GITLAB_TOKEN is missing, "
            "invalid, or expired.\nCreate a new token with the `read_api` scope "
            "and update GITLAB_TOKEN."
        )
    if resp.status_code == 404:
        sys.exit(
            "Error 404: not found. Check the project path (group/repo) and the "
            "MR number, and that your token can see this project."
        )
    if not resp.ok:
        sys.exit(f"Error {resp.status_code}: {resp.reason}\n{resp.text[:500]}")


# --- MR reference parsing ----------------------------------------------------

URL_RE = re.compile(
    r"^https?://[^/]+/(?P<project>.+?)/-/merge_requests/(?P<iid>\d+)")
# "group/repo!7"
BANG_RE = re.compile(r"^(?P<project>.+?)!(?P<iid>\d+)$")
# "group/repo 7"  (also tolerates "group/repo#7")
SPACE_RE = re.compile(r"^(?P<project>.+?)[\s#](?P<iid>\d+)$")


def parse_mr_reference(ref):
    """Parse an MR reference into (project_path, iid).

    Accepts a full URL, "group/repo!7", or "group/repo 7".
    """
    ref = ref.strip()
    for pattern in (URL_RE, BANG_RE, SPACE_RE):
        match = pattern.match(ref)
        if match:
            return match.group("project").strip("/"), int(match.group("iid"))
    sys.exit(
        "Error: could not parse the MR reference. Use one of:\n"
        "    https://gitlab.example.com/group/repo/-/merge_requests/7\n"
        "    group/repo!7\n"
        "    group/repo 7"
    )


def encode_project(path):
    """URL-encode a project path so "group/repo" is a single path segment."""
    return urllib.parse.quote(path, safe="")


# --- Image attachments -------------------------------------------------------

# Matches GitLab upload references inside Markdown, e.g. /uploads/<secret>/name.png
UPLOAD_RE = re.compile(r"/uploads/(?P<secret>[0-9a-fA-F]+)/(?P<fname>[^)\s?]+)")


def localize_uploads(gl, text, project_id, prefix, out_dir):
    """Download images referenced as /uploads/<secret>/<file> and rewrite the text.

    GitLab serves attachments behind auth; the browser URL returns HTML for a
    token, so we use the read-only REST uploads API instead:
        GET /projects/:id/uploads/:secret/:filename
    Files are saved under `<out_dir>/gitlab-images/` and the Markdown link is
    rewritten to that local relative path, so Claude can open the image with Read.

    Returns (rewritten_text, [saved_absolute_paths]).
    """
    if not text or not project_id:
        return text, []

    subdir = "gitlab-images"
    target_dir = os.path.join(out_dir, subdir)
    saved = []

    def repl(match):
        secret = match.group("secret")
        fname = match.group("fname")
        display_name = os.path.basename(urllib.parse.unquote(fname))
        safe_name = f"{prefix}-{secret[:8]}-{display_name}"
        local_path = os.path.join(target_dir, safe_name)

        # Tolerant, GET-only fetch: one missing image must not abort the run.
        try:
            resp = gl.session.get(
                f"{gl.api}/projects/{project_id}/uploads/{secret}/{fname}",
                timeout=30)
        except requests.RequestException:
            return match.group(0)
        if not resp.ok or not resp.content:
            return match.group(0)

        os.makedirs(target_dir, exist_ok=True)
        with open(local_path, "wb") as fh:
            fh.write(resp.content)
        saved.append(os.path.abspath(local_path))
        return f"{subdir}/{safe_name}"

    return UPLOAD_RE.sub(repl, text), saved


def localize_mr_images(gl, mr, discussions, out_dir):
    """Rewrite upload links in the MR description and discussion notes in place.

    Returns the list of saved image paths so the caller can report the count.
    """
    project_id = mr.get("project_id")
    prefix = f"mr{mr.get('iid', '')}"
    total = []

    new_desc, saved = localize_uploads(
        gl, mr.get("description"), project_id, prefix, out_dir)
    mr["description"] = new_desc
    total += saved

    for disc in (discussions or []):
        for note in disc.get("notes", []):
            if note.get("system", False):
                continue
            new_body, saved = localize_uploads(
                gl, note.get("body"), project_id, prefix, out_dir)
            note["body"] = new_body
            total += saved

    return total


# --- Rendering ---------------------------------------------------------------

def fmt_labels(labels):
    return ", ".join(f"`{l}`" for l in labels) if labels else "_none_"


def fmt_people(people):
    names = [p.get("name", p.get("username", "?")) for p in (people or [])]
    return ", ".join(names) if names else "_none_"


def render_header(mr):
    """Render the MR metadata block."""
    lines = ["# Merge Request Review", ""]
    lines.append(f"## {mr.get('title', '(no title)')}")
    lines.append("")

    ref = mr.get("references", {}).get("full") or f"!{mr.get('iid')}"
    author = mr.get("author", {}).get("name", "_unknown_")
    src, tgt = mr.get("source_branch", "?"), mr.get("target_branch", "?")
    draft = mr.get("draft", mr.get("work_in_progress", False))

    meta = [
        ("Reference", f"`{ref}`"),
        ("Web link", mr.get("web_url", "_n/a_")),
        ("State", mr.get("state", "_unknown_")),
        ("Author", author),
        ("Assignees", fmt_people(mr.get("assignees"))),
        ("Reviewers", fmt_people(mr.get("reviewers"))),
        ("Labels", fmt_labels(mr.get("labels", []))),
        ("Branch", f"`{src}` → `{tgt}`"),
        ("Merge status", mr.get("merge_status", "_unknown_")),
        ("Draft", "yes" if draft else "no"),
    ]
    for label, value in meta:
        lines.append(f"- **{label}:** {value}")

    lines.append("")
    lines.append("### Description")
    lines.append("")
    desc = (mr.get("description") or "").strip()
    lines.append(desc if desc else "_(no description)_")
    return "\n".join(lines)


def render_commits(commits):
    """Render the commit list as a compact bulleted history."""
    lines = ["### Commits", ""]
    if not commits:
        lines.append("_(no commits)_")
        return "\n".join(lines)
    for c in commits:
        short = c.get("short_id", "")
        title = (c.get("title") or "").strip()
        author = c.get("author_name", "")
        lines.append(f"- `{short}` {title} — _{author}_")
    return "\n".join(lines)


def render_changes(changes, max_diff):
    """Render per-file diffs in fenced ```diff blocks, truncating long ones.

    The MR `/changes` endpoint returns each changed file with a unified `diff`
    string. Very large diffs are truncated to `max_diff` lines so the generated
    Markdown stays small enough to reason about.
    """
    lines = ["### Code changes", ""]
    if not changes:
        lines.append("_(no file changes)_")
        return "\n".join(lines)

    for change in changes:
        old_path = change.get("old_path", "")
        new_path = change.get("new_path", "")
        # Show a rename explicitly; otherwise just the file path.
        if old_path and new_path and old_path != new_path:
            heading = f"{old_path} → {new_path}"
        else:
            heading = new_path or old_path

        flags = []
        if change.get("new_file"):
            flags.append("added")
        if change.get("deleted_file"):
            flags.append("deleted")
        if change.get("renamed_file"):
            flags.append("renamed")
        suffix = f" ({', '.join(flags)})" if flags else ""

        lines.append(f"#### `{heading}`{suffix}")
        lines.append("")

        diff = change.get("diff", "") or ""
        diff_lines = diff.splitlines()
        truncated = False
        if len(diff_lines) > max_diff:
            diff_lines = diff_lines[:max_diff]
            truncated = True

        lines.append("```diff")
        lines.extend(diff_lines)
        lines.append("```")
        if truncated:
            lines.append("")
            lines.append(
                f"_… diff truncated to {max_diff} lines "
                f"(use --max-diff to show more)._")
        lines.append("")

    return "\n".join(lines)


def render_discussion(discussions):
    """Render human (non-system) discussion notes, preserving thread grouping."""
    lines = ["### Discussion", ""]
    any_human = False
    for disc in discussions:
        thread = [n for n in disc.get("notes", []) if not n.get("system", False)]
        if not thread:
            continue
        any_human = True
        for note in thread:
            author = note.get("author", {}).get("name", "someone")
            resolved = note.get("resolved")
            status = ""
            if resolved is True:
                status = " _(resolved)_"
            elif resolved is False:
                status = " _(unresolved)_"
            body = (note.get("body") or "").strip()
            lines.append(f"- **{author}**{status}: {body}")
        lines.append("")
    if not any_human:
        lines.append("_(no discussion)_")
    return "\n".join(lines)


def write_markdown(path, sections):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n\n".join(sections))
        fh.write("\n")


def main():
    parser = argparse.ArgumentParser(
        description="Read one GitLab merge request (strictly read-only).")
    parser.add_argument("reference",
                        help="MR URL, group/repo!7, or 'group/repo 7'")
    parser.add_argument("--max-diff", type=int, default=600,
                        help="Truncate each file diff to N lines (default 600)")
    parser.add_argument("--out", default=os.path.join(".claude", "MR.md"))
    # Images in the MR description / discussion are downloaded and linked locally
    # so Claude can view them. On by default; --no-images skips it.
    parser.add_argument("--images", dest="images", action="store_true",
                        default=True,
                        help="Download referenced images and link them locally")
    parser.add_argument("--no-images", dest="images", action="store_false",
                        help="Do not download images (keep original upload links)")
    args = parser.parse_args()

    base_url, token = load_config()
    gl = GitLabReadOnly(base_url, token)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    project_path, iid = parse_mr_reference(args.reference)
    project = encode_project(project_path)
    mr_base = f"/projects/{project}/merge_requests/{iid}"

    # All read-only GETs:
    mr = gl.get(mr_base).json()
    commits = list(gl.get_paginated(mr_base + "/commits"))
    changes = gl.get(mr_base + "/changes").json().get("changes", [])
    discussions = list(gl.get_paginated(mr_base + "/discussions"))

    saved = []
    if args.images:
        # Note: image downloads are GET-only, preserving the read-only guarantee.
        saved = localize_mr_images(gl, mr, discussions, out_dir)

    sections = [
        render_header(mr),
        render_commits(commits),
        render_changes(changes, args.max_diff),
        render_discussion(discussions),
    ]
    write_markdown(args.out, sections)

    msg = (f"Wrote MR !{iid} ({len(changes)} changed file(s), "
           f"{len(commits)} commit(s)) to {args.out}")
    if saved:
        img_dir = os.path.join(out_dir, "gitlab-images")
        msg += (f"\nDownloaded {len(saved)} image(s) to {img_dir} "
                f"— open them with Read to view.")
    print(msg)


if __name__ == "__main__":
    main()
