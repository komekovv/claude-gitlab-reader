# claude-gitlab-reader

A **read-only** [Claude Code](https://docs.claude.com/en/docs/claude-code) plugin for reading your GitLab work.
It ships one plugin, **`gitlab-reader`**, with one skill that Claude uses on its own when you:

- paste a GitLab issue, work item or merge request link,
- mention a ref such as `group/repo!219` or `group/repo#186`,
- ask what GitLab tasks, merge requests or reviews you have,
- ask whether a task or merge request is deployed, or paste a pipeline link.

For a merge request, Claude gets the metadata, deploy status, pipeline status, commits, diffs and discussion,
then reviews it. For a task, it reads the description, the discussion, any attached mockups and the deploy
status of the merge requests linked to it. For "my work", it lists your assigned issues, assigned merge
requests and merge requests waiting for your review. For a pipeline, it reads the jobs and the log of each
failed job.

**Deploy status** assumes deploys run as a deploy-stage job on a pushed tag: a merge request counts as deployed
when such a job succeeded on a tag whose history contains its merge commit (checked with the repository's
`merge_base`). Deploy jobs on branches, such as a manual one on `development`, are shown on their own line.

Works with self-hosted GitLab 15.7+ through the REST API v4. Python 3.8+, no extra packages.

## Safe by design

- **Read-only.** The script can only send HTTP `GET`: it cannot comment, approve, merge or edit. Claude may run
  only this script without asking.
- **The token stays out of files and chat.** `GITLAB_TOKEN` is read from the environment and never written
  anywhere. A token with the `read_api` scope is enough.
- **Secrets are masked.** Tokens, API keys, private keys, passwords in URLs and secret-named values
  (`password = "…"`, and `.env` / YAML / properties entries in diffs) become `[MASKED:<kind>]` before Claude
  reads anything. A secret added in a diff is reported as a security finding. Job logs get the same masking
  plus `export NAME=value` and `token=…` values.

## Install

In an interactive Claude Code session:

```
/plugin marketplace add komekovv/claude-gitlab-reader
/plugin install gitlab-reader@komekov-plugins
```

Update later with `/plugin update gitlab-reader@komekov-plugins`.

## Configure

| Variable       | Meaning                                     | Example                        |
| -------------- | ------------------------------------------- | ------------------------------ |
| `GITLAB_URL`   | Base URL of your instance (no trailing `/`) | `https://gitlab.mycompany.com` |
| `GITLAB_TOKEN` | Personal access token, `read_api` scope     | `glpat-xxxxxxxxxxxxxxxxxxxx`   |

Set both in the shell that starts Claude Code, then restart Claude Code.

```powershell
# Windows (persistent)
setx GITLAB_URL "https://gitlab.mycompany.com"
setx GITLAB_TOKEN "glpat-xxxxxxxxxxxxxxxxxxxx"
```

```bash
# macOS / Linux
export GITLAB_URL="https://gitlab.mycompany.com"
export GITLAB_TOKEN="glpat-xxxxxxxxxxxxxxxxxxxx"
```

Keep the token in an environment variable, not in a committed file or `settings.json`.

## Use

Ask in your own words:

> Review core/web!219
>
> https://gitlab.mycompany.com/core/web/-/work_items/186
>
> What do I have on GitLab?
>
> Is core/web#186 deployed yet?
>
> Why did https://gitlab.mycompany.com/core/web/-/pipelines/4193 fail?

Or call the skill directly: `/gitlab-reader:gitlab group/repo!219`.

| You give | Claude reads | Written to (in the current project) |
|---|---|---|
| MR URL or `group/repo!N` | metadata, deploy status, pipeline, commits, diffs, discussion | `.claude/gitlab/mr/<repo>-<N>.md` |
| issue / work item URL or `group/repo#N` | description, discussion, linked MRs with their deploy status | `.claude/gitlab/task/<repo>-<N>.md` |
| an MR or task with `--deploy` | the deploy status only | `.claude/gitlab/{mr,task}/<repo>-<N>-deploy.md` |
| pipeline URL | jobs, failed job logs (error lines + last 80 lines) | `.claude/gitlab/pipeline/<repo>-<N>.md` |
| `group/repo --pipelines` | the latest 10 pipelines with their deploy jobs | `.claude/gitlab/pipeline/<repo>-pipelines.md` |
| `group/repo`, a project URL, or nothing | assigned issues and MRs, MRs waiting for your review | `.claude/gitlab/assigned.md` |

Attached images are saved in `images/` next to the file, and Claude opens them. Lists show a short excerpt of
each description; ask about one item to get it in full. Add `.claude/` (or `.claude/gitlab/`) to your project's
`.gitignore`.

Options Claude can pass when they help: `--deploy`, `--pipelines`, `--state opened|closed|all`,
`--label <name>`, `--no-mrs`, `--max-diff <lines>` (default 600), `--images` / `--no-images`, `--out-dir <dir>`.

Deploy status looks at the project's newest 100 successful or manual jobs; a merge older than that reads as
"unknown".

## Upgrading from 1.x

- `/gitlab-tasks` and `/gitlab-mr` are replaced by the single `gitlab` skill; Claude picks the right mode itself.
- `requests` is no longer needed.
- Output moved from `.claude/TASKS.md` and `.claude/MR.md` to `.claude/gitlab/`.
- The `group/repo 7` form is gone: use `group/repo!7` for a merge request and `group/repo#7` for an issue.

## Development

```bash
cd plugins/gitlab-reader/scripts
python -m unittest test_gitlab            # offline checks
python gitlab.py group/repo!219           # live run, writes .claude/gitlab/ in the current folder
```

After a change, bump `version` in both `plugins/gitlab-reader/.claude-plugin/plugin.json` and
`.claude-plugin/marketplace.json`, otherwise `/plugin update` keeps the cached copy.

## Layout

```
claude-gitlab-reader/
├── .claude-plugin/marketplace.json     # marketplace manifest
└── plugins/gitlab-reader/
    ├── .claude-plugin/plugin.json
    ├── skills/gitlab/SKILL.md          # what Claude does and when
    └── scripts/
        ├── gitlab.py                   # GET-only fetcher, standard library only
        └── test_gitlab.py
```

## License

MIT. See [`LICENSE`](LICENSE).
