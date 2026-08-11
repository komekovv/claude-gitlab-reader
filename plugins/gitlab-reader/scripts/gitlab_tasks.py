#!/usr/bin/env python3
"""Fetch GitLab issues and merge requests assigned to the authenticated user.

This script is part of a small, read-only Claude Code plugin. It talks to a
self-hosted GitLab instance over the REST API v4 and writes a clean Markdown
digest (default: .claude/TASKS.md) that Claude then reads and summarizes.

Configuration comes exclusively from environment variables so no secret is ever
written to disk:

    GITLAB_URL    Base URL of the instance, e.g. https://gitlab.mycompany.com
    GITLAB_TOKEN  Personal access token with the `read_api` scope

Usage:
    python gitlab_tasks.py [TARGET] [flags]

TARGET (optional, auto-detected):
    (omitted)          Everything assigned to me (issues + MRs), all projects
    group/repo         Only my assigned items in that single project
    <issue or MR URL>  A single item, fully expanded with its discussion

Flags:
    --state opened|closed|all   Filter by state (default: opened)
    --label <name>              Only items carrying this label
    --no-mrs                    Skip merge requests (issues only)
    --out <path>                Output file (default: .claude/TASKS.md)

Only HTTP GET requests are issued; this tool never modifies GitLab state.
"""

import argparse
import os
import re
import sys
import urllib.parse

try:
    import requests
except ImportError:  # pragma: no cover - surfaced to the user as a friendly hint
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

    # Normalize the base URL to ".../api/v4" without a trailing slash.
    return url.rstrip("/"), token


class GitLab:
    """Thin, read-only GitLab REST API v4 client.

    Every request goes through `get()`, which centralizes auth, error handling,
    and — importantly — guarantees the HTTP method is always GET.
    """

    def __init__(self, base_url, token):
        self.api = base_url + "/api/v4"
        self.session = requests.Session()
        # PRIVATE-TOKEN is GitLab's header for personal access tokens.
        self.session.headers.update({"PRIVATE-TOKEN": token})

    def get(self, path, params=None):
        """Perform a single GET request and return the parsed JSON + response."""
        url = self.api + path
        try:
            resp = self.session.get(url, params=params, timeout=30)
        except requests.RequestException as exc:
            sys.exit(f"Error: could not reach GitLab at {url}\n  {exc}")

        _raise_for_friendly_status(resp)
        return resp

    def get_paginated(self, path, params=None):
        """Yield every item across all pages, following the X-Next-Page header.

        GitLab returns pagination hints in response headers; X-Next-Page is empty
        on the final page. This avoids relying on a fixed page count.
        """
        params = dict(params or {})
        params.setdefault("per_page", 100)
        page = 1
        while page:
            params["page"] = page
            resp = self.get(path, params=params)
            items = resp.json()
            for item in items:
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
            "Error 404: not found. Double-check the project path (group/repo), "
            "the issue/MR number, and that your token can see this project."
        )
    if not resp.ok:
        sys.exit(f"Error {resp.status_code}: {resp.reason}\n{resp.text[:500]}")


# --- Target parsing ----------------------------------------------------------

# Matches a GitLab issue / work-item / MR web URL, capturing project, kind, iid.
# Examples:
#   https://gitlab.co/group/sub/repo/-/merge_requests/7
#   https://gitlab.co/group/sub/repo/-/issues/42
#   https://gitlab.co/group/sub/repo/-/work_items/186   (newer issue UI)
URL_RE = re.compile(
    r"^https?://[^/]+/(?P<project>.+?)/-/"
    r"(?P<kind>issues|work_items|merge_requests)/(?P<iid>\d+)"
)


def classify_target(target):
    """Figure out what the user asked for.

    Returns one of:
        ("all", None)                        -> everything assigned to me
        ("project", "group/repo")            -> one project's assigned items
        ("single", {kind, project, iid})     -> one specific issue or MR
    """
    if not target:
        return "all", None

    match = URL_RE.match(target.strip())
    if match:
        kind = match.group("kind")
        # GitLab's newer "work_items" URLs point at issues; use the issues API,
        # which reliably returns the item and its discussion thread.
        if kind == "work_items":
            kind = "issues"
        return "single", {
            "kind": kind,
            "project": match.group("project"),
            "iid": int(match.group("iid")),
        }

    # Otherwise treat it as a project path like "group/repo" (or "group/sub/repo").
    return "project", target.strip().strip("/")


def encode_project(path):
    """URL-encode a project path so "group/repo" becomes a valid path segment."""
    return urllib.parse.quote(path, safe="")


# Matches GitLab upload references inside Markdown, e.g. /uploads/<secret>/name.png
UPLOAD_RE = re.compile(r"/uploads/(?P<secret>[0-9a-fA-F]+)/(?P<fname>[^)\s?]+)")


def localize_uploads(gl, text, project_id, prefix, out_dir):
    """Download images referenced as /uploads/<secret>/<file> and rewrite the text.

    GitLab serves attachments behind auth; the browser URL (project/uploads/...)
    returns HTML for a token, so we use the REST uploads API instead:
        GET /projects/:id/uploads/:secret/:filename
    Each file is saved under `<out_dir>/gitlab-images/` and the Markdown link is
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

        # Tolerant fetch: a single missing image must not abort the whole run.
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


def localize_item_images(gl, item, discussions, out_dir):
    """Rewrite upload links in an item's description (and any discussion notes).

    Mutates `item['description']` and note bodies in place. Returns the count of
    images successfully downloaded so the caller can report it.
    """
    project_id = item.get("project_id")
    prefix = str(item.get("iid", "item"))
    total = []

    new_desc, saved = localize_uploads(
        gl, item.get("description"), project_id, prefix, out_dir)
    item["description"] = new_desc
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


# --- Formatting helpers ------------------------------------------------------

def fmt_labels(labels):
    return ", ".join(f"`{l}`" for l in labels) if labels else "_none_"


def fmt_meta_line(label, value):
    return f"- **{label}:** {value}"


def render_item(item, kind, discussions=None):
    """Render a single issue or MR as a Markdown section.

    `discussions`, when provided, appends the (non-system) conversation — used
    for the single-item / full-URL mode.
    """
    lines = []
    icon = "🔀" if kind == "merge_requests" else "📝"
    lines.append(f"### {icon} {item.get('title', '(no title)')}")
    lines.append("")

    ref = item.get("references", {}).get("full") or f"#{item.get('iid')}"
    lines.append(fmt_meta_line("Reference", f"`{ref}`"))
    lines.append(fmt_meta_line("Web link", item.get("web_url", "_n/a_")))
    lines.append(fmt_meta_line("State", item.get("state", "_unknown_")))
    lines.append(fmt_meta_line("Labels", fmt_labels(item.get("labels", []))))

    due = item.get("due_date") or "_none_"
    lines.append(fmt_meta_line("Due date", due))

    milestone = item.get("milestone")
    lines.append(fmt_meta_line(
        "Milestone", milestone["title"] if milestone else "_none_"))

    if kind == "merge_requests":
        src = item.get("source_branch", "?")
        tgt = item.get("target_branch", "?")
        lines.append(fmt_meta_line("Branch", f"`{src}` → `{tgt}`"))
        draft = item.get("draft", item.get("work_in_progress", False))
        lines.append(fmt_meta_line("Draft", "yes" if draft else "no"))

    lines.append("")
    lines.append("**Description:**")
    lines.append("")
    desc = (item.get("description") or "").strip()
    lines.append(desc if desc else "_(no description)_")
    lines.append("")

    if discussions:
        lines.append("**Discussion:**")
        lines.append("")
        notes = _human_notes(discussions)
        if not notes:
            lines.append("_(no discussion)_")
        for note in notes:
            author = note.get("author", {}).get("name", "someone")
            body = (note.get("body") or "").strip()
            lines.append(f"- **{author}:** {body}")
        lines.append("")

    return "\n".join(lines)


def _human_notes(discussions):
    """Flatten discussion threads to non-system notes (real human comments)."""
    notes = []
    for disc in discussions:
        for note in disc.get("notes", []):
            if not note.get("system", False):
                notes.append(note)
    return notes


# --- Fetch routines ----------------------------------------------------------

def fetch_current_user(gl):
    """Return the authenticated user's dict (id + username), for filtering."""
    return gl.get("/user").json()


def fetch_assigned(gl, kind, project=None, state="opened", label=None, user=None):
    """Fetch issues or merge_requests assigned to the current user.

    Uses `scope=assigned_to_me` on global/project endpoints so we do not need to
    special-case the username. State/label filters are applied server-side.
    """
    params = {"scope": "assigned_to_me"}
    if state and state != "all":
        params["state"] = state
    if label:
        params["labels"] = label

    if project:
        path = f"/projects/{encode_project(project)}/{kind}"
    else:
        path = f"/{kind}"

    return list(gl.get_paginated(path, params=params))


def fetch_single(gl, target):
    """Fetch one issue or MR (by URL) plus its discussion thread."""
    kind = target["kind"]
    project = encode_project(target["project"])
    iid = target["iid"]

    item = gl.get(f"/projects/{project}/{kind}/{iid}").json()
    discussions = list(gl.get_paginated(
        f"/projects/{project}/{kind}/{iid}/discussions"))
    return item, discussions


# --- Output ------------------------------------------------------------------

def group_by_project(items):
    """Group items by their project path for a scannable, per-project layout."""
    groups = {}
    for item in items:
        ref = item.get("references", {}).get("full", "")
        # references.full looks like "group/repo#12" or "group/repo!7".
        project = re.split(r"[#!]", ref)[0] if ref else "(unknown project)"
        groups.setdefault(project, []).append(item)
    return dict(sorted(groups.items()))


def write_markdown(path, sections, title):
    """Write the assembled Markdown to `path`, creating parent dirs as needed."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"# {title}\n\n")
        fh.write("\n\n".join(sections))
        fh.write("\n")


def main():
    parser = argparse.ArgumentParser(
        description="Fetch GitLab issues/MRs assigned to you (read-only).")
    parser.add_argument("target", nargs="?", default=None,
                        help="group/repo, a full issue/MR URL, or nothing")
    parser.add_argument("--state", choices=["opened", "closed", "all"],
                        default="opened")
    parser.add_argument("--label", default=None)
    parser.add_argument("--no-mrs", action="store_true",
                        help="Only fetch issues, skip merge requests")
    parser.add_argument("--out", default=os.path.join(".claude", "TASKS.md"))
    # Image handling: download attachments and rewrite links to local files so
    # Claude can view them. Defaults to ON for a single item, OFF for lists
    # (a list can reference a lot of images). Use --images / --no-images to force.
    parser.add_argument("--images", dest="images", action="store_true",
                        default=None,
                        help="Download referenced images and link them locally")
    parser.add_argument("--no-images", dest="images", action="store_false",
                        help="Do not download images (keep original upload links)")
    args = parser.parse_args()

    base_url, token = load_config()
    gl = GitLab(base_url, token)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    mode, spec = classify_target(args.target)

    # --- Single item (full URL) mode -----------------------------------------
    if mode == "single":
        item, discussions = fetch_single(gl, spec)
        want_images = True if args.images is None else args.images
        saved = []
        if want_images:
            saved = localize_item_images(gl, item, discussions, out_dir)
        section = render_item(item, spec["kind"], discussions=discussions)
        title = f"GitLab item: {item.get('title', '')}"
        write_markdown(args.out, [section], title)
        msg = f"Wrote 1 item to {args.out}"
        if saved:
            img_dir = os.path.join(out_dir, "gitlab-images")
            msg += (f"\nDownloaded {len(saved)} image(s) to {img_dir} "
                    f"— open them with Read to view.")
        print(msg)
        return

    # --- List modes (all projects, or one project) ---------------------------
    project = spec if mode == "project" else None

    issues = fetch_assigned(gl, "issues", project=project,
                            state=args.state, label=args.label)
    mrs = []
    if not args.no_mrs:
        mrs = fetch_assigned(gl, "merge_requests", project=project,
                             state=args.state, label=args.label)

    # Tag each item with its kind so rendering picks the right fields.
    tagged = [(i, "issues") for i in issues] + [(m, "merge_requests") for m in mrs]

    # In list mode, only download images when explicitly asked (could be many).
    total_images = []
    if args.images:
        for it, _ in tagged:
            total_images += localize_item_images(gl, it, None, out_dir)

    sections = []
    grouped = group_by_project([it for it, _ in tagged])
    kind_by_id = {id(it): k for it, k in tagged}

    if not tagged:
        sections.append("_No items assigned to you match this query._")
    else:
        for proj, proj_items in grouped.items():
            sections.append(f"## {proj}")
            for it in proj_items:
                sections.append(render_item(it, kind_by_id[id(it)]))

    scope = f"project {project}" if project else "all projects"
    title = (f"GitLab tasks assigned to me — {scope} "
             f"(state: {args.state}"
             + (f", label: {args.label}" if args.label else "") + ")")
    write_markdown(args.out, sections, title)

    msg = f"Wrote {len(issues)} issue(s) and {len(mrs)} MR(s) to {args.out}"
    if total_images:
        img_dir = os.path.join(out_dir, "gitlab-images")
        msg += (f"\nDownloaded {len(total_images)} image(s) to {img_dir} "
                f"— open them with Read to view.")
    print(msg)


if __name__ == "__main__":
    main()
