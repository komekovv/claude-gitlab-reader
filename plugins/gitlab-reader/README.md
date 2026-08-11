# gitlab-reader — a read-only GitLab plugin for Claude Code

A small [Claude Code](https://docs.claude.com/en/docs/claude-code) plugin that lets
you read your GitLab work from inside Claude Code. It adds two slash commands that
fetch data from a **self-hosted** GitLab instance via the REST API v4 and hand
Claude a clean Markdown digest to summarize and review.

- **`/gitlab-tasks`** — the issues and merge requests assigned to you, summarized and grouped by project.
- **`/gitlab-mr`** — one merge request, opened and reviewed (summary, file-by-file walkthrough, and risks).

Both commands are **strictly read-only**. The scripts issue HTTP `GET` requests
only — they can never create, edit, comment on, approve, or merge anything in
GitLab. `/gitlab-mr` in particular is built so that read-only is a *structural*
property: its client class has no write methods at all.

## Plugin layout

```
gitlab-reader/
├── .claude-plugin/
│   └── plugin.json          # manifest (name, version, description, author)
├── commands/
│   ├── gitlab-tasks.md      # /gitlab-tasks slash command
│   └── gitlab-mr.md         # /gitlab-mr slash command
├── scripts/
│   ├── gitlab_tasks.py      # issues + MRs fetcher (GET only)
│   └── gitlab_mr.py         # read-only MR reader (GET only)
├── requirements.txt         # requests>=2.28
├── .env.example
├── README.md
└── LICENSE                  # MIT
```

The command files call the bundled scripts through `${CLAUDE_PLUGIN_ROOT}`, so the
plugin works no matter where it is installed from.

## Requirements

- Python 3.8+
- [`requests`](https://pypi.org/project/requests/) (`pip install -r requirements.txt`)
- A self-hosted GitLab (any version — REST API v4 only)
- A personal access token with the **`read_api`** scope

## Configuration

The scripts read two environment variables and **never write your token to any
file**:

| Variable       | Meaning                                     | Example                        |
| -------------- | ------------------------------------------- | ------------------------------ |
| `GITLAB_URL`   | Base URL of your instance (no trailing `/`) | `https://gitlab.mycompany.com` |
| `GITLAB_TOKEN` | Personal access token, `read_api` scope     | `glpat-xxxxxxxxxxxxxxxxxxxx`    |

Create the token in GitLab under **Settings → Access Tokens**, selecting only the
**`read_api`** scope.

**Windows (PowerShell), current session:**

```powershell
$env:GITLAB_URL = "https://gitlab.mycompany.com"
$env:GITLAB_TOKEN = "glpat-xxxxxxxxxxxxxxxxxxxx"
```

**Windows (persist across sessions), then restart Claude Code:**

```powershell
setx GITLAB_URL "https://gitlab.mycompany.com"
setx GITLAB_TOKEN "glpat-xxxxxxxxxxxxxxxxxxxx"
```

**macOS / Linux:**

```bash
export GITLAB_URL="https://gitlab.mycompany.com"
export GITLAB_TOKEN="glpat-xxxxxxxxxxxxxxxxxxxx"
```

The environment variables must be set in the shell that launches Claude Code.

## Install (local marketplace)

This plugin lives in your local marketplace at `~/.claude/plugins/local/`. In an
interactive Claude Code session:

```
/plugin marketplace add ~/.claude/plugins/local
/plugin install gitlab-reader@local
```

If the `local` marketplace is already added, just enable/refresh `gitlab-reader`
from `/plugin`.

## Usage

### `/gitlab-tasks`

```
/gitlab-tasks                              # everything assigned to me (issues + MRs)
/gitlab-tasks group/repo                   # only my items in that project
/gitlab-tasks https://gitlab.co/g/r/-/issues/42   # one item, fully expanded
/gitlab-tasks --state all --label urgent   # filter by state and label
/gitlab-tasks --no-mrs                     # issues only
```

Flags: `--state opened|closed|all` (default `opened`), `--label <name>`,
`--no-mrs`, `--out <path>` (default `.claude/TASKS.md`).

### `/gitlab-mr`

```
/gitlab-mr https://gitlab.co/group/repo/-/merge_requests/7
/gitlab-mr group/repo!7
/gitlab-mr group/repo 7
/gitlab-mr group/repo!7 --max-diff 200
```

Flags: `--max-diff <lines>` (default `600`, truncates each file's diff),
`--out <path>` (default `.claude/MR.md`).

> **Read-only:** `/gitlab-mr` cannot edit, comment on, approve, or merge. If you
> ask Claude to change an MR, it will remind you to do that yourself in GitLab.

## Running the scripts directly

```bash
python scripts/gitlab_tasks.py --state all
python scripts/gitlab_mr.py group/repo!7 --max-diff 300
```

## How it works

- **Auth:** the `read_api` token is sent in GitLab's `PRIVATE-TOKEN` header.
- **Pagination:** list endpoints are fully paged by following the `X-Next-Page`
  response header.
- **Project paths:** `group/repo` is URL-encoded into a valid API path segment.
- **Errors:** `401` (bad/expired token) and `404` (wrong project or MR) produce
  clear, friendly messages instead of raw stack traces.

## License

MIT. See [`LICENSE`](LICENSE).
