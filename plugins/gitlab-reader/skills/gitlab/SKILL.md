---
name: gitlab
description: Read the user's work on their (self-hosted) GitLab, read-only. Use when the user pastes a GitLab issue, work item or merge request link, mentions a ref such as group/repo!123 or group/repo#45, asks to review a merge request, or asks what GitLab tasks, merge requests or reviews they have.
argument-hint: "[issue or MR URL | group/repo!N | group/repo#N | group/repo]"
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
| merge request URL or `group/repo!N` | one MR: metadata, pipeline, commits, diffs, discussion | `.claude/gitlab/mr/<repo>-<N>.md` |
| issue or work item URL, or `group/repo#N` | one task with its discussion | `.claude/gitlab/task/<repo>-<N>.md` |
| `group/repo`, a project URL, or nothing | assigned issues, assigned MRs, MRs waiting for the user's review | `.claude/gitlab/assigned.md` |

Flags when useful: `--state opened|closed|all`, `--label <name>`, `--no-mrs`, `--max-diff <lines>` (default 600), `--images` / `--no-images` (images are on for one item, off for lists).

The script reads `GITLAB_URL` and `GITLAB_TOKEN` from the environment. If it prints an error (missing variable, 401, 404), tell the user what it says and stop; never ask for or handle the token yourself.

## Then

Read the file named on the script's `Wrote` line. If it printed `Images:` lines, open those images with Read too: task descriptions often carry the design mockups.

- **List:** a short triage view grouped by project. Call out overdue, blocked or high-priority items and MRs waiting for review. Link each item.
- **Task:** what has to be done, the acceptance details, what the images show, and open questions from the discussion.
- **Merge request:** a one-line summary; file by file, what changed and why it matters; risks (bugs, missing tests, edge cases, security, breaking changes); pipeline status and unresolved threads.

## Rules

- Read-only. Fetch GitLab data only through this script. If the user asks to comment, approve, merge, edit or close something, tell them to do it in GitLab themselves.
- `[MASKED:<kind>]` marks a secret the script hid. Do not try to recover it. A masked secret added in a diff is a security finding: report it.
