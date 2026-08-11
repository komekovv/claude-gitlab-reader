# claude-gitlab-reader

A **read-only** [Claude Code](https://docs.claude.com/en/docs/claude-code) plugin
marketplace for reading your GitLab work from inside Claude Code. It ships one
plugin, **`gitlab-reader`**, with two slash commands:

- **`/gitlab-tasks`** — summarize the issues and merge requests assigned to you, grouped by project.
- **`/gitlab-mr`** — open one merge request and review it (summary, file-by-file walkthrough, risks).

Both commands are **strictly read-only** — the scripts issue HTTP `GET` requests
only, so they can never create, edit, comment on, approve, or merge anything in
GitLab. Works with **self-hosted** GitLab (any version) via the REST API v4.

> Replace `<your-github-username>` below with the account this repo lives under.

## Install (for anyone)

In an interactive Claude Code session:

```
/plugin marketplace add <your-github-username>/claude-gitlab-reader
```

```
/plugin install gitlab-reader@komekov-plugins
```

That's it — the `/gitlab-tasks` and `/gitlab-mr` commands become available.

To update later:

```
/plugin update gitlab-reader@komekov-plugins
```

## Requirements

- Python 3.8+
- [`requests`](https://pypi.org/project/requests/) — `pip install requests>=2.28`
- A GitLab personal access token with the **`read_api`** scope

## Configuration

The scripts read two environment variables and **never write your token to any
file**:

| Variable       | Meaning                                     | Example                        |
| -------------- | ------------------------------------------- | ------------------------------ |
| `GITLAB_URL`   | Base URL of your instance (no trailing `/`) | `https://gitlab.mycompany.com` |
| `GITLAB_TOKEN` | Personal access token, `read_api` scope     | `glpat-xxxxxxxxxxxxxxxxxxxx`    |

Set them in the shell that launches Claude Code, then restart Claude Code.

**Windows (PowerShell), persistent:**

```powershell
setx GITLAB_URL "https://gitlab.mycompany.com"
setx GITLAB_TOKEN "glpat-xxxxxxxxxxxxxxxxxxxx"
```

**macOS / Linux:**

```bash
export GITLAB_URL="https://gitlab.mycompany.com"
export GITLAB_TOKEN="glpat-xxxxxxxxxxxxxxxxxxxx"
```

> Keep the token out of any committed file. Prefer an OS environment variable
> over `settings.json`. See [`plugins/gitlab-reader/.env.example`](plugins/gitlab-reader/.env.example).

## Usage

```
/gitlab-tasks                              # everything assigned to me
/gitlab-tasks group/repo                   # only that project
/gitlab-tasks https://gitlab.co/g/r/-/issues/42   # one item, fully expanded
/gitlab-mr group/repo!7                    # open + review one merge request
```

Full flags and behavior are documented in the plugin's own README:
[`plugins/gitlab-reader/README.md`](plugins/gitlab-reader/README.md).

### Images

Task/MR descriptions and discussions often embed screenshots and mockups. The
plugin downloads those attachments through the GitLab uploads API and rewrites
the links to local files, so Claude can actually **view** them. Images are on by
default for a single item; use `--images` to enable them for list queries and
`--no-images` to skip.

## Repository layout

```
claude-gitlab-reader/
├── .claude-plugin/
│   └── marketplace.json          # marketplace manifest (what /plugin reads)
└── plugins/
    └── gitlab-reader/            # the plugin
        ├── .claude-plugin/plugin.json
        ├── commands/            # /gitlab-tasks, /gitlab-mr
        ├── scripts/             # GET-only Python (requests)
        ├── requirements.txt
        ├── .env.example
        ├── README.md
        └── LICENSE
```

## License

MIT. See [`LICENSE`](LICENSE).
