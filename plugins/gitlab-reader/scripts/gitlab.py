#!/usr/bin/env python3
"""Read-only GitLab reader used by the gitlab-reader Claude Code plugin.

One entry point; what to read is decided from the reference:
    (nothing)                        my work: assigned issues, assigned MRs, MRs waiting for my review
    group/repo  or a project URL     the same, limited to one project
    group/repo#186  or issue/work-item URL   one task with its discussion and linked MRs' deploy status
    group/repo!219  or merge request URL     one MR with deploy status, commits, diffs and discussion
                                             (--deploy: the deploy status only)
    pipeline URL (.../-/pipelines/4193)      one pipeline: jobs, and the log tail of failed jobs
    group/repo --pipelines                   the project's latest pipelines with their deploy jobs

Markdown for Claude to read is written under .claude/gitlab/ in the current directory:
    assigned.md, task/<repo>-<iid>.md, mr/<repo>-<iid>.md, attached images in task/images and mr/images.

Read-only: every request goes through GitLab, which can only send GET.
Secrets found in the fetched text are masked before anything is written.
Config: GITLAB_URL and GITLAB_TOKEN (read_api scope). Python 3.8+, standard library only.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

DEFAULT_OUT_DIR = os.path.join(".claude", "gitlab")


# --- Configuration and HTTP (GET only) ----------------------------------------

def load_config():
    """Return (base_url, token) from the environment, or exit naming what is missing."""
    url = os.environ.get("GITLAB_URL", "").strip()
    token = os.environ.get("GITLAB_TOKEN", "").strip()
    missing = [name for name, value in (("GITLAB_URL", url), ("GITLAB_TOKEN", token)) if not value]
    if missing:
        sys.exit(
            f"Error: missing environment variable(s): {' and '.join(missing)}.\n"
            "Set them in the shell that starts Claude Code, then restart it:\n"
            '    GITLAB_URL="https://gitlab.mycompany.com"\n'
            '    GITLAB_TOKEN="<token with the read_api scope>"')
    return url.rstrip("/"), token


def _exit_for_status(code, reason, body):
    """Turn an HTTP error into a short, actionable message and exit."""
    if code == 401:
        sys.exit("Error 401: authentication failed. GITLAB_TOKEN is missing, invalid or "
                 "expired. Create a token with the read_api scope and update it.")
    if code == 403:
        sys.exit("Error 403: forbidden. The token cannot read this resource.")
    if code == 404:
        sys.exit("Error 404: not found. Check the project path and the issue/MR number, "
                 "and that your token can see this project.")
    sys.exit(f"Error {code}: {reason}\n{body}")


class GitLab:
    """Read-only GitLab REST v4 client: it has no way to send anything but GET."""

    def __init__(self, base_url, token):
        self.api = base_url + "/api/v4"
        self._token = token

    def _open(self, url):
        request = urllib.request.Request(url)  # no body, so the method is always GET
        # Unredirected: the token is not forwarded if GitLab redirects, e.g. to object storage.
        request.add_unredirected_header("PRIVATE-TOKEN", self._token)
        return urllib.request.urlopen(request, timeout=30)

    def get(self, path, params=None):
        """GET a JSON endpoint and return (data, headers)."""
        url = self.api + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        try:
            with self._open(url) as resp:
                return json.load(resp), resp.headers
        except urllib.error.HTTPError as exc:
            _exit_for_status(exc.code, exc.reason, exc.read(500).decode("utf-8", "replace"))
        except urllib.error.URLError as exc:
            sys.exit(f"Error: could not reach GitLab at {self.api}\n  {exc.reason}")

    def get_optional(self, path, params=None):
        """GET a JSON endpoint; None on any error, for lookups that must not stop the run."""
        url = self.api + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        try:
            with self._open(url) as resp:
                return json.load(resp)
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def get_paginated(self, path, params=None):
        """Yield every item of a list endpoint, following the X-Next-Page header."""
        params = dict(params or {}, per_page=100)
        page = 1
        while page:
            params["page"] = page
            items, headers = self.get(path, params)
            yield from items
            next_page = (headers.get("X-Next-Page") or "").strip()
            page = int(next_page) if next_page else None

    def get_bytes(self, path):
        """GET raw bytes (attachments); None on failure so one bad image never stops a run."""
        try:
            with self._open(self.api + path) as resp:
                return resp.read()
        except (urllib.error.URLError, OSError, ValueError):
            return None


def encode_project(path):
    """URL-encode a project path so "group/repo" is one API path segment."""
    return urllib.parse.quote(path, safe="")


# --- Reference parsing ----------------------------------------------------------

ITEM_URL_RE = re.compile(
    r"^https?://[^/]+/(?P<project>.+?)/-/(?P<kind>issues|work_items|merge_requests)/(?P<iid>\d+)")
PIPELINE_URL_RE = re.compile(r"^https?://[^/]+/(?P<project>.+?)/-/pipelines/(?P<iid>\d+)")
SHORT_RE = re.compile(r"^(?P<project>[^\s#!]+)(?P<sep>[#!])(?P<iid>\d+)$")
PROJECT_URL_RE = re.compile(r"^https?://[^/]+/(?P<project>[^?#\s]+?)/?(?:[?#].*)?$")
PROJECT_PATH_RE = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+")


def parse_ref(ref):
    """Classify a reference and return (mode, project_path, iid).

    mode is "mine" (nothing given), "project", "task" (issue or work item), "mr" or "pipeline".
    """
    ref = (ref or "").strip()
    if not ref:
        return "mine", None, None
    match = PIPELINE_URL_RE.match(ref)
    if match:
        return "pipeline", match["project"].strip("/"), int(match["iid"])
    for pattern in (ITEM_URL_RE, SHORT_RE):
        match = pattern.match(ref)
        if match:
            parts = match.groupdict()
            is_mr = parts.get("kind") == "merge_requests" or parts.get("sep") == "!"
            return ("mr" if is_mr else "task"), parts["project"].strip("/"), int(parts["iid"])
    match = PROJECT_URL_RE.match(ref)
    if match and "/-/" not in ref:
        return "project", match.group("project"), None
    if PROJECT_PATH_RE.fullmatch(ref):
        return "project", ref.strip("/"), None
    sys.exit("Error: could not understand the reference. Use one of:\n"
             "    an issue, work item or merge request URL\n"
             "    group/repo#186   (issue)\n"
             "    group/repo!219   (merge request)\n"
             "    a pipeline URL   (.../-/pipelines/4193)\n"
             "    group/repo       (my items in one project; add --pipelines for its pipelines)")


def _slug(project):
    return project.rstrip("/").rsplit("/", 1)[-1]


# --- Secret masking ---------------------------------------------------------------

_SECRET_NAME = (r"[A-Za-z0-9_.\-]*(?:password|passwd|secret|token|api[_-]?key|apikey|"
                r"private[_-]?key|access[_-]?key|client[_-]?secret|credentials?)[A-Za-z0-9_.\-]*")

# (kind, pattern). When a pattern has a group named "s", only that part is replaced.
SECRET_PATTERNS = [
    ("private-key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)),
    ("gitlab-token", re.compile(
        r"\bgl(?:pat|dt|rt|ptt|cbt|oas|ft|imt|soat|agent)-[A-Za-z0-9_.\-]{16,}")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+(?P<s>[A-Za-z0-9._~+/\-]{20,}=*)")),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:(?P<s>[^\s@/]+)@")),
    # A secret-named key with a quoted value: the key stays readable, the value is masked.
    ("secret", re.compile(r"(?i)(?<![\w.\-])" + _SECRET_NAME +
                          r"[\"']?\s*[:=]\s*([\"'])(?!\[MASKED)(?P<s>[^\s\"']{6,})\1")),
]

# Config files (.env, *.properties, *.yml, ...) also get unquoted values masked.
CONFIG_FILE_RE = re.compile(
    r"(?i)(?:^|/)(?:\.env[^/]*|docker-compose[^/]*|[^/]+\.(?:properties|ya?ml|ini|conf|cfg|toml|env))$")
CONFIG_SECRET_PATTERNS = [
    ("secret", re.compile(r"(?im)^[+\- ]?[ \t]*(?:\$[ \t]+)?(?:export[ \t]+)?" + _SECRET_NAME +
                          r"[ \t]*[:=][ \t]*(?![\"']?\$[{(])(?!\[MASKED)[\"']?(?P<s>[^\s\"'#]{4,})")),
]


def mask_secrets(text, patterns=SECRET_PATTERNS):
    """Replace secrets with [MASKED:<kind>] and return (text, count)."""
    count = 0
    for kind, pattern in patterns:
        def replace(match, kind=kind):
            nonlocal count
            count += 1
            if "s" not in match.re.groupindex:
                return f"[MASKED:{kind}]"
            start, end = match.span("s")
            return match.string[match.start():start] + f"[MASKED:{kind}]" + match.string[end:match.end()]
        text = pattern.sub(replace, text)
    return text, count


# --- Image attachments ---------------------------------------------------------------

UPLOAD_RE = re.compile(r"/uploads/(?P<secret>[0-9a-fA-F]{16,})/(?P<fname>[^)\s?\"'/]+)")


def localize_uploads(gl, text, project_id, prefix, images_dir, md_dir):
    """Download /uploads/<secret>/<file> attachments and point the links at local copies.

    The browser URL answers a token with an HTML sign-in page, so the read-only uploads API
    (GET /projects/:id/uploads/:secret/:filename) is used. Returns (text, saved_paths).
    """
    if not text or not project_id:
        return text, []
    saved = []

    def replace(match):
        data = gl.get_bytes(f"/projects/{project_id}/uploads/{match['secret']}/{match['fname']}")
        if not data:
            return match.group(0)
        original = os.path.basename(urllib.parse.unquote(match["fname"]))
        name = re.sub(r"[^\w.\-]", "_", f"{prefix}-{match['secret'][:8]}-{original}")
        path = os.path.join(images_dir, name)
        os.makedirs(images_dir, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        saved.append(os.path.abspath(path))
        return os.path.relpath(path, md_dir).replace(os.sep, "/")

    return UPLOAD_RE.sub(replace, text), saved


def localize_item(gl, item, discussions, images_dir, md_dir, prefix):
    """Localize images in an item's description and its non-system notes, in place."""
    saved = []
    item["description"], found = localize_uploads(
        gl, item.get("description"), item.get("project_id"), prefix, images_dir, md_dir)
    saved += found
    for discussion in discussions or []:
        for note in discussion.get("notes", []):
            if not note.get("system"):
                note["body"], found = localize_uploads(
                    gl, note.get("body"), item.get("project_id"), prefix, images_dir, md_dir)
                saved += found
    return saved


# --- Markdown rendering -----------------------------------------------------------------

def _ref(item):
    return (item.get("references") or {}).get("full") or f"#{item.get('iid')}"


def _project_of(item):
    return re.split(r"[#!]", _ref(item))[0] or "(unknown project)"


def _labels(labels):
    return ", ".join(f"`{label}`" for label in labels) if labels else "_none_"


def _people(people):
    return ", ".join(p.get("name") or p.get("username", "?") for p in people or []) or "_none_"


def _meta(pairs):
    return "\n".join(f"- **{key}:** {value}" for key, value in pairs)


def _demote(text, min_level):
    """Push headings in fetched Markdown below the document's own levels (code blocks untouched)."""
    lines, in_code = [], False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        elif not in_code:
            match = re.match(r"#{1,6}(?=\s)", line)
            if match:
                line = "#" * min(6, len(match.group(0)) + min_level - 1) + line[match.end():]
        lines.append(line)
    return "\n".join(lines)


def _text(value, level=1, short=False, empty="_(no description)_"):
    """Fetched Markdown made safe to embed: headings demoted, optionally shortened for lists."""
    text = (value or "").strip()
    if short and len(text) > 600:
        cut = text.rfind("\n", 0, 600)
        text = text[:cut if cut > 0 else 600].rstrip()
        if text.count("```") % 2:
            text += "\n```"  # never leave a code block open for the rest of the file
        text += "\n\n_… shortened; open this item for the full text._"
    return _demote(text, level) if text else empty


def render_notes(discussions):
    """Non-system notes as bullets, with resolved state where GitLab tracks it."""
    lines = []
    for discussion in discussions:
        for note in discussion.get("notes", []):
            if note.get("system"):
                continue
            state = {True: " _(resolved)_", False: " _(unresolved)_"}.get(note.get("resolved"), "")
            author = (note.get("author") or {}).get("name", "someone")
            lines.append(f"- **{author}**{state}: {_text(note.get('body'), 5, empty='')}")
    return "\n".join(lines) or "_(no discussion)_"


def render_task(issue, discussions=None, h="###", short=False):
    parts = [
        f"{h} {issue.get('title') or '(no title)'}",
        _meta([
            ("Reference", f"`{_ref(issue)}`"),
            ("Web link", issue.get("web_url", "_n/a_")),
            ("State", issue.get("state", "_unknown_")),
            ("Author", (issue.get("author") or {}).get("name", "_unknown_")),
            ("Assignees", _people(issue.get("assignees"))),
            ("Labels", _labels(issue.get("labels"))),
            ("Due date", issue.get("due_date") or "_none_"),
            ("Milestone", (issue.get("milestone") or {}).get("title", "_none_")),
        ]),
        "**Description:**\n\n" + _text(issue.get("description"), len(h) + 1, short),
    ]
    if discussions is not None:
        parts.append("**Discussion:**\n\n" + render_notes(discussions))
    return "\n\n".join(parts)


def _mr_meta(mr, full=False):
    pairs = [
        ("Reference", f"`{_ref(mr)}`"),
        ("Web link", mr.get("web_url", "_n/a_")),
        ("State", mr.get("state", "_unknown_")),
        ("Author", (mr.get("author") or {}).get("name", "_unknown_")),
        ("Assignees", _people(mr.get("assignees"))),
        ("Reviewers", _people(mr.get("reviewers"))),
        ("Labels", _labels(mr.get("labels"))),
        ("Branch", f"`{mr.get('source_branch', '?')}` → `{mr.get('target_branch', '?')}`"),
        ("Draft", "yes" if mr.get("draft", mr.get("work_in_progress")) else "no"),
        ("Merge status", mr.get("detailed_merge_status") or mr.get("merge_status") or "_unknown_"),
    ]
    if full:
        pipeline = mr.get("head_pipeline") or {}
        pairs.append(("Pipeline", f"{pipeline.get('status')} ({pipeline.get('web_url')})"
                      if pipeline else "_none_"))
    return pairs


def render_mr_summary(mr, h="####"):
    return "\n\n".join([f"{h} {mr.get('title') or '(no title)'}", _meta(_mr_meta(mr)),
                        "**Description:**\n\n" + _text(mr.get("description"), len(h) + 1, short=True)])


def render_commits(commits):
    lines = [f"- `{c.get('short_id', '')}` {(c.get('title') or '').strip()} — _{c.get('author_name', '')}_"
             for c in commits]
    return "\n".join(lines) or "_(no commits)_"


def _fence(text):
    """A code fence longer than any backtick run inside text, so the block cannot end early."""
    return "`" * max(3, max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)


def render_changes(diffs, max_diff):
    """Each changed file as a fenced diff; long diffs truncated, config-file secrets masked.

    Returns (markdown, masked_count).
    """
    if not diffs:
        return "_(no file changes)_", 0
    lines, masked = [], 0
    for change in diffs:
        old, new = change.get("old_path", ""), change.get("new_path", "")
        flags = [word for word, key in (("added", "new_file"), ("deleted", "deleted_file"),
                                        ("renamed", "renamed_file")) if change.get(key)]
        title = f"{old} → {new}" if old and new and old != new else (new or old)
        lines += [f"### `{title}`" + (f" ({', '.join(flags)})" if flags else ""), ""]
        diff = change.get("diff") or ""
        if not diff:
            lines += ["_(GitLab returned no diff: binary, too large or collapsed)_", ""]
            continue
        if CONFIG_FILE_RE.search(new or old):
            diff, found = mask_secrets(diff, CONFIG_SECRET_PATTERNS)
            masked += found
        body = diff.splitlines()
        fence = _fence(diff)
        lines += [fence + "diff", *body[:max_diff], fence]
        if len(body) > max_diff:
            lines += ["", f"_… truncated to {max_diff} of {len(body)} lines (use --max-diff to show more)._"]
        lines.append("")
    return "\n".join(lines), masked


def render_grouped(items, render_one):
    """Items grouped under a heading per project, projects sorted by path."""
    groups = {}
    for item in items:
        groups.setdefault(_project_of(item), []).append(item)
    parts = []
    for project in sorted(groups):
        parts.append(f"### {project}")
        parts += [render_one(item) for item in groups[project]]
    return parts


# --- Deploy status ----------------------------------------------------------------------------

def _utc(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _when(ts):
    return _utc(ts).strftime("%Y-%m-%d %H:%M UTC") if ts else "?"


def _is_deploy_job(job):
    return job.get("stage") == "deploy" or "deploy" in (job.get("name") or "").lower()


def deploy_status(gl, project_id, mr):
    """Markdown saying whether a merged MR's commit reached a deploy job.

    Deploys here are pipelines on a pushed tag; a deploy-stage job that succeeded on a tag whose
    history contains the merge commit means the change is deployed. Branch deploy jobs (e.g. a
    manual one on `development`) are reported on their own line.
    """
    if mr.get("state") != "merged":
        return f"- **Deployed:** no, the merge request is not merged (state: {mr.get('state', '?')})."
    sha = mr.get("merge_commit_sha") or mr.get("squash_commit_sha") or mr.get("sha")
    merged_at = mr.get("merged_at")
    base = f"/projects/{project_id}"
    # shortcut: one page of the newest 100 success/manual jobs; older merges read as "outside the window".
    jobs = gl.get_optional(base + "/jobs", {"scope[]": ["success", "manual"], "per_page": 100})
    if not sha or not merged_at or jobs is None:
        return "- **Deployed:** unknown, the project's jobs could not be read."

    checked = {}

    def contains(job):
        """True/False whether the job's pipeline commit has the merge commit; None if unknown."""
        pipeline_sha = (job.get("pipeline") or {}).get("sha")
        if pipeline_sha not in checked:
            if pipeline_sha == sha:
                checked[pipeline_sha] = True
            else:
                found = gl.get_optional(base + "/repository/merge_base", {"refs[]": [sha, pipeline_sha]})
                checked[pipeline_sha] = None if found is None else found.get("id") == sha
        return checked[pipeline_sha]

    # Oldest first, and only jobs created after the merge: the first hit is the first deploy.
    deploys = sorted((j for j in jobs if _is_deploy_job(j) and _utc(j["created_at"]) >= _utc(merged_at)),
                     key=lambda j: j["created_at"])
    lines = [f"- **Commit:** `{sha[:8]}`, merged {_when(merged_at)} into `{mr.get('target_branch', '?')}`"]

    # The page is full and its oldest job is newer than the merge: earlier deploys are not visible.
    cut_off = len(jobs) == 100 and _utc(min(j["created_at"] for j in jobs)) > _utc(merged_at)
    tag_hit = next((j for j in deploys if j.get("tag") and j["status"] == "success" and contains(j)), None)
    if tag_hit:
        which = "with tag" if cut_off else "first with tag"
        lines.append(f"- **Deployed:** yes, {which} `{tag_hit['ref']}`: `{tag_hit['name']}` succeeded "
                     f"{_when(tag_hit.get('finished_at'))} ({tag_hit.get('web_url')})")
        if cut_off:
            lines.append("- _Older deploys are outside the newest 100 jobs, so it may have shipped earlier._")
    else:
        tried = sum(1 for j in deploys if j.get("tag") and j["status"] == "success")
        if cut_off:
            lines.append("- **Deployed:** unknown, the merge is older than the newest 100 jobs; "
                         "check the project's tag pipelines.")
        elif tried:
            lines.append(f"- **Deployed:** not yet; none of the {tried} successful tag deploy(s) since "
                         "the merge contains this commit.")
        else:
            lines.append("- **Deployed:** not yet; no tag has been deployed since the merge.")
        if None in checked.values():
            lines.append("- _Some commit comparisons failed, so this may be incomplete._")

    for ref in sorted({j["ref"] for j in deploys if not j.get("tag")}):
        branch_jobs = [j for j in deploys if not j.get("tag") and j["ref"] == ref]
        hit = next((j for j in branch_jobs if j["status"] == "success" and contains(j)), None)
        if hit:
            lines.append(f"- **Branch `{ref}`:** deployed by `{hit['name']}` {_when(hit.get('finished_at'))}")
            continue
        waiting = next((j for j in reversed(branch_jobs) if j["status"] == "manual" and contains(j)), None)
        if waiting:
            lines.append(f"- **Branch `{ref}`:** `{waiting['name']}` is manual and has not been run.")
    return "\n".join(lines)


# --- Pipelines -------------------------------------------------------------------------------

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SECTION_RE = re.compile(r"section_(?:start|end):\d+:[^\s\r]*")  # GitLab's collapsible log sections
RUNNER_PREFIX_RE = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z \d+[OE]\+? ?")  # runner timestamps + stream
ERROR_LINE_RE = re.compile(r"(?i)\b(?:error|failed|fatal|exception)\b")
LOG_SECRET_PATTERNS = CONFIG_SECRET_PATTERNS + [
    ("secret", re.compile(r"(?i)(?<![\w.\-])" + _SECRET_NAME + r"=(?!\[MASKED)(?P<s>[^\s\"'&,;]{6,})")),
]
LOG_TAIL = 80
LOG_ERRORS = 20
MAX_LOGS = 3
PIPELINE_LIST = 10


def clean_log(raw, tail=LOG_TAIL):
    """A job log made short and plain, secrets masked: error lines from before the tail, then the tail.

    Returns (text, masked_count). Colours, section markers and runner timestamps are removed.
    """
    lines = []
    for line in ANSI_RE.sub("", raw.decode("utf-8", "replace")).split("\n"):
        line = line.rstrip("\r").rsplit("\r", 1)[-1]  # a carriage return overwrites the line on screen
        cleaned = RUNNER_PREFIX_RE.sub("", SECTION_RE.sub("", line))
        if cleaned.strip() or not line:
            lines.append(cleaned)
    head, last = lines[:-tail], lines[-tail:]
    errors = [line for line in head if ERROR_LINE_RE.search(line)][-LOG_ERRORS:]
    text = "\n".join(last).strip("\n")
    if errors:
        text = "\n".join(["# error lines earlier in the log:", *errors, f"# last {tail} lines:", text])
    text, log_found = mask_secrets(text, LOG_SECRET_PATTERNS)
    text, found = mask_secrets(text)
    return text, log_found + found


def _job_line(job):
    extra = ["allowed to fail"] if job.get("allow_failure") and job.get("status") == "failed" else []
    if job.get("duration"):
        extra.append(f"{int(job['duration'])}s")
    if job.get("finished_at"):
        extra.append(_when(job["finished_at"]))
    details = f" ({', '.join(extra)})" if extra else ""
    return f"- {job.get('stage')} › `{job.get('name')}`: **{job.get('status')}**{details} {job.get('web_url', '')}"


# --- Builders: each returns (markdown, output_path, saved_images, masked_count) -------------

def render_linked_mrs(gl, mrs):
    """Each merge request linked to a task with its deploy status (checked in the MR's own project)."""
    parts = [f"### `{_ref(mr)}`: {mr.get('title') or '(no title)'}\n\n- **Web link:** {mr.get('web_url')}\n"
             + deploy_status(gl, mr.get("project_id"), mr) for mr in mrs]
    return "\n\n".join(parts) or "_(no linked merge requests)_"


def build_task(gl, project, iid, args, out_dir):
    base = f"/projects/{encode_project(project)}/issues/{iid}"
    issue, _ = gl.get(base)
    # Merge requests that mention or close the task, possibly in other projects.
    linked = render_linked_mrs(gl, gl.get_optional(base + "/related_merge_requests") or [])
    md_dir = os.path.join(out_dir, "task")
    if args.deploy:
        markdown = "\n\n".join([f"# Deploy status: {issue.get('title') or '(no title)'}",
                                _meta([("Reference", f"`{_ref(issue)}`"), ("Web link", issue.get("web_url")),
                                       ("State", issue.get("state"))]),
                                "## Linked merge requests", linked])
        return markdown, os.path.join(md_dir, f"{_slug(project)}-{iid}-deploy.md"), [], 0
    discussions = list(gl.get_paginated(base + "/discussions"))
    saved = []
    if args.images is not False:
        saved = localize_item(gl, issue, discussions, os.path.join(md_dir, "images"), md_dir,
                              f"{_slug(project)}-{iid}")
    path = os.path.join(md_dir, f"{_slug(project)}-{iid}.md")
    markdown = render_task(issue, discussions, h="#") + "\n\n## Linked merge requests\n\n" + linked
    return markdown, path, saved, 0


def build_mr(gl, project, iid, args, out_dir):
    base = f"/projects/{encode_project(project)}/merge_requests/{iid}"
    mr, _ = gl.get(base)
    deploy = deploy_status(gl, mr.get("project_id"), mr)
    md_dir = os.path.join(out_dir, "mr")
    if args.deploy:
        markdown = "\n\n".join([f"# Deploy status: {mr.get('title') or '(no title)'}",
                                _meta(_mr_meta(mr, full=True)), "## Deploy", deploy])
        return markdown, os.path.join(md_dir, f"{_slug(project)}-{iid}-deploy.md"), [], 0
    commits = list(gl.get_paginated(base + "/commits"))
    # shortcut: /diffs needs GitLab 15.7+; older servers answer 404 here.
    diffs = list(gl.get_paginated(base + "/diffs"))
    discussions = list(gl.get_paginated(base + "/discussions"))
    saved = []
    if args.images is not False:
        saved = localize_item(gl, mr, discussions, os.path.join(md_dir, "images"), md_dir,
                              f"{_slug(project)}-{iid}")
    changes, masked = render_changes(diffs, args.max_diff)
    markdown = "\n\n".join([
        f"# Merge request: {mr.get('title') or '(no title)'}",
        _meta(_mr_meta(mr, full=True)),
        "## Deploy", deploy,
        "## Description", _text(mr.get("description"), 3),
        "## Commits", render_commits(commits),
        "## Code changes", changes,
        "## Discussion", render_notes(discussions),
    ])
    return markdown, os.path.join(md_dir, f"{_slug(project)}-{iid}.md"), saved, masked


def build_pipeline(gl, project, pipeline_id, args, out_dir):
    base = f"/projects/{encode_project(project)}"
    pipeline, _ = gl.get(f"{base}/pipelines/{pipeline_id}")
    jobs, _ = gl.get(f"{base}/pipelines/{pipeline_id}/jobs", {"per_page": 100})
    jobs.sort(key=lambda j: j["id"])
    parts = [
        f"# Pipeline #{pipeline_id}: {pipeline.get('status')} on `{pipeline.get('ref')}`",
        _meta([
            ("Web link", pipeline.get("web_url", "_n/a_")),
            ("Ref", f"{'tag' if pipeline.get('tag') else 'branch'} `{pipeline.get('ref')}`"),
            ("Commit", f"`{(pipeline.get('sha') or '')[:8]}`"),
            ("Source", pipeline.get("source", "?")),
            ("Started by", (pipeline.get("user") or {}).get("name", "_unknown_")),
            ("Created", _when(pipeline.get("created_at"))),
            ("Finished", _when(pipeline.get("finished_at"))),
            ("Duration", f"{pipeline['duration']}s" if pipeline.get("duration") else "_n/a_"),
        ]),
        "## Jobs", "\n".join(_job_line(job) for job in jobs) or "_(no jobs)_",
    ]
    masked = 0
    for job in [j for j in jobs if j.get("status") == "failed"][:MAX_LOGS]:
        parts.append(f"## Log of failed job `{job.get('name')}`")
        raw = gl.get_bytes(f"{base}/jobs/{job['id']}/trace")
        if raw is None:
            parts.append("_(the log could not be read)_")
            continue
        log, found = clean_log(raw)
        masked += found
        fence = _fence(log)
        parts.append(f"{fence}\n{log}\n{fence}")
    return "\n\n".join(parts), os.path.join(out_dir, "pipeline", f"{_slug(project)}-{pipeline_id}.md"), [], masked


def build_pipelines(gl, project, args, out_dir):
    base = f"/projects/{encode_project(project)}"
    pipelines, _ = gl.get(f"{base}/pipelines", {"per_page": PIPELINE_LIST})
    lines = []
    for pipeline in pipelines:
        jobs = gl.get_optional(f"{base}/pipelines/{pipeline['id']}/jobs", {"per_page": 100}) or []
        kind = "tag" if any(j.get("tag") for j in jobs) else "branch" if jobs else "ref"
        deploys = ", ".join(f"`{j['name']}` {j['status']}" for j in jobs if _is_deploy_job(j)) or "none"
        lines.append(f"- [#{pipeline['id']}]({pipeline.get('web_url')}) **{pipeline.get('status')}** on {kind} "
                     f"`{pipeline.get('ref')}` (`{(pipeline.get('sha') or '')[:8]}`, {pipeline.get('source')}, "
                     f"{_when(pipeline.get('created_at'))}); deploy jobs: {deploys}")
    markdown = "\n\n".join([f"# Latest {PIPELINE_LIST} pipelines: {project}",
                            "\n".join(lines) or "_(no pipelines)_"])
    return markdown, os.path.join(out_dir, "pipeline", f"{_slug(project)}-pipelines.md"), [], 0


def build_list(gl, project, args, out_dir):
    me, _ = gl.get("/user")
    base = f"/projects/{encode_project(project)}" if project else ""
    query = {"scope": "all"}  # global list endpoints default to created_by_me
    if args.state != "all":
        query["state"] = args.state
    if args.label:
        query["labels"] = args.label

    issues = list(gl.get_paginated(base + "/issues", dict(query, assignee_id=me["id"])))
    sections = [("Assigned issues", issues, lambda i: render_task(i, h="####", short=True))]
    mrs = []
    if not args.no_mrs:
        assigned = list(gl.get_paginated(base + "/merge_requests", dict(query, assignee_id=me["id"])))
        seen = {mr["id"] for mr in assigned}
        reviews = [mr for mr in gl.get_paginated(base + "/merge_requests", dict(query, reviewer_id=me["id"]))
                   if mr["id"] not in seen]
        sections += [("Assigned merge requests", assigned, render_mr_summary),
                     ("Merge requests waiting for my review", reviews, render_mr_summary)]
        mrs = assigned + reviews

    saved = []
    if args.images:
        for kind, items in (("task", issues), ("mr", mrs)):
            for item in items:
                saved += localize_item(gl, item, None, os.path.join(out_dir, kind, "images"), out_dir,
                                       f"{_slug(_project_of(item))}-{item.get('iid')}")

    filters = f"state: {args.state}" + (f", label: {args.label}" if args.label else "")
    parts = [f"# My GitLab work — {f'project {project}' if project else 'all projects'} ({filters})",
             f"_Signed in as @{me.get('username')}._"]
    for title, items, render_one in sections:
        parts.append(f"## {title} ({len(items)})")
        parts += render_grouped(items, render_one) or ["_None._"]
    name = f"assigned-{_slug(project)}.md" if project else "assigned.md"
    return "\n\n".join(parts), os.path.join(out_dir, name), saved, 0


# --- Main ----------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Read GitLab issues, merge requests, deploy status and pipelines (read-only).")
    parser.add_argument("ref", nargs="?",
                        help="issue/MR/pipeline URL, group/repo#N, group/repo!N, group/repo, or nothing")
    parser.add_argument("--state", choices=["opened", "closed", "all"], default="opened",
                        help="list filter (default: opened)")
    parser.add_argument("--label", help="list filter: only items with this label")
    parser.add_argument("--no-mrs", action="store_true", help="list: issues only")
    parser.add_argument("--max-diff", type=int, default=600, help="lines shown per file diff (default: 600)")
    parser.add_argument("--images", dest="images", action="store_true", default=None,
                        help="download attached images (default: on for one item, off for lists)")
    parser.add_argument("--no-images", dest="images", action="store_false")
    parser.add_argument("--deploy", action="store_true",
                        help="merge request or task: only the deploy status (short file)")
    parser.add_argument("--pipelines", action="store_true",
                        help=f"project: its latest {PIPELINE_LIST} pipelines with their deploy jobs")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="default: .claude/gitlab")
    args = parser.parse_args()

    base_url, token = load_config()
    gl = GitLab(base_url, token)
    mode, project, iid = parse_ref(args.ref)
    out_dir = os.path.abspath(args.out_dir)
    if mode == "task":
        markdown, path, saved, masked = build_task(gl, project, iid, args, out_dir)
    elif mode == "mr":
        markdown, path, saved, masked = build_mr(gl, project, iid, args, out_dir)
    elif mode == "pipeline":
        markdown, path, saved, masked = build_pipeline(gl, project, iid, args, out_dir)
    elif args.pipelines:
        if not project:
            sys.exit("Error: --pipelines needs a project, e.g. group/repo --pipelines")
        markdown, path, saved, masked = build_pipelines(gl, project, args, out_dir)
    else:
        markdown, path, saved, masked = build_list(gl, project, args, out_dir)

    markdown, found = mask_secrets(markdown)
    masked += found + markdown.count(token)
    markdown = markdown.replace(token, "[MASKED:gitlab-token]")

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(markdown.rstrip() + "\n")
    print(f"Wrote {path}")
    for folder in sorted({os.path.dirname(p) for p in saved}):
        print(f"Images: {sum(os.path.dirname(p) == folder for p in saved)} saved in {folder} "
              "- open each with Read.")
    if masked:
        print(f"Masked {masked} secret(s); they appear as [MASKED:<kind>].")


if __name__ == "__main__":
    main()
