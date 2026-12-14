---
name: gitlab
description: Read the user's work on their (self-hosted) GitLab, read-only. Use when the user pastes a GitLab issue, work item, merge request or pipeline link, mentions a ref such as group/repo!123 or group/repo#45, asks to review a merge request, asks whether a task or merge request is deployed (or which tag shipped it), asks why a pipeline failed or what a project's pipelines are doing, or asks what GitLab tasks, merge requests or reviews they have.
argument-hint: "[issue, MR or pipeline URL | group/repo!N | group/repo#N | group/repo] [--deploy | --pipelines]"
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab.py"), Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab.py" *), Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab.py"), Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab.py" *), Read
---

# GitLab reader

Fetch GitLab data with the bundled script, then read what it wrote and answer.

Reference: $ARGUMENTS
(If empty, take the link or ref from the conversation. No reference at all means the user's own work list.)

## Run

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab.py" <reference> [flags]
```

Run it with the Bash tool, exactly in this form; use `python3` if `python` is missing. The script decides what to read from the reference:

| Reference | Reads | Writes |
|---|---|---|
| merge request URL or `group/repo!N` | one MR: metadata, deploy status, pipeline, commits, diffs, discussion | `.claude/gitlab/mr/<repo>-<N>.md` |
| issue or work item URL, or `group/repo#N` | one task with its discussion and the deploy status of its linked MRs | `.claude/gitlab/task/<repo>-<N>.md` |
| MR or task ref with `--deploy` | only the deploy status (no diffs, no discussion) | `.claude/gitlab/{mr,task}/<repo>-<N>-deploy.md` |
| pipeline URL (`.../-/pipelines/N`) | one pipeline: jobs, and the log of failed jobs (error lines and the last 80 lines) | `.claude/gitlab/pipeline/<repo>-<N>.md` |
| `group/repo --pipelines` | the project's latest 10 pipelines with their deploy jobs | `.claude/gitlab/pipeline/<repo>-pipelines.md` |
| `group/repo`, a project URL, or nothing | assigned issues, assigned MRs, MRs waiting for the user's review | `.claude/gitlab/assigned.md` |

When the question is only "is it deployed?" or "which tag has it?", pass `--deploy`: it costs a few requests instead of the whole MR.

Flags when useful: `--deploy`, `--pipelines`, `--state opened|closed|all`, `--label <name>`, `--no-mrs`, `--max-diff <lines>` (default 600), `--images` / `--no-images` (images are on for one item, off for lists).

The script reads `GITLAB_URL` and `GITLAB_TOKEN` from the environment. If it prints an error (missing variable, 401, 404), tell the user what it says and stop; never ask for or handle the token yourself.

## Then

Read the file named on the script's `Wrote` line. If it printed `Images:` lines, open those images with Read too: task descriptions often carry the design mockups.

- **List:** a short triage view grouped by project. Call out overdue, blocked or high-priority items and MRs waiting for review. Link each item.
- **Task:** what has to be done, the acceptance details, what the images show, and open questions from the discussion.
- **Merge request:** a one-line summary; file by file, what changed and why it matters; risks (bugs, missing tests, edge cases, security, breaking changes); pipeline status, deploy status and unresolved threads.
- **Deploy status:** per merge request, deployed or not, the first tag that shipped it and when, and any branch deploy job that is manual and not run. A deploy counts only when a deploy job on a tag that contains the merge commit succeeded; say "unknown" when the file says so, never guess from dates. A task with no linked merge request has nothing deployed.
- **Pipeline:** which job failed and the likely cause from its log, quoting the decisive lines; for a list, what ran on which tag or branch and which deploys succeeded, are manual, or failed.

## Rules

- Read-only. Fetch GitLab data only through this script. If the user asks to comment, approve, merge, edit or close something, tell them to do it in GitLab themselves.
- `[MASKED:<kind>]` marks a secret the script hid. Do not try to recover it. A masked secret added in a diff is a security finding: report it. One in a job log is usually a CI variable: mention it only if the log prints it in a way the project should fix.
- Retrying, cancelling or running a pipeline or a manual deploy job is a write: tell the user to do it in GitLab.
