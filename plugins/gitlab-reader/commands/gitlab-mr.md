---
description: Open one GitLab merge request (read-only) and review it — summary, file-by-file walkthrough, and risks.
argument-hint: "<MR URL | group/repo!7 | group/repo 7> [--max-diff <lines>] [--no-images] [--out <path>]"
allowed-tools: Bash(python:*), Bash(python3:*), Read
---

Open a single GitLab merge request and review it for me.

## Steps

1. Run the read-only MR reader, passing my arguments straight through. The script
   ships with this plugin, so resolve it via `${CLAUDE_PLUGIN_ROOT}`:

   ```
   python "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab_mr.py" $ARGUMENTS
   ```

   (If `python` is not found, use `python3`.) The script reads `GITLAB_URL` and
   `GITLAB_TOKEN` from the environment and writes `.claude/MR.md` in the current
   project (or the `--out` path). It issues **HTTP GET requests only**.

2. If the script prints an error about a missing environment variable or a
   401/404, relay it to me plainly and stop.

3. Read the generated `.claude/MR.md` (metadata, description, commits, per-file
   diffs, and discussion).

4. **Images:** if the script's output says it downloaded images (they live in a
   `gitlab-images/` folder next to `MR.md`, and the Markdown links now point at
   those local files), **Read each of those image files** so you can see the
   screenshots/mockups in the description or discussion, and factor them into your
   review. (Images are on by default; `--no-images` skips them.)

5. Review the MR for me:
   - **One-line summary** of what the MR does.
   - **File-by-file walkthrough**: what changed in each file and why it matters.
   - **Risks**: likely bugs, missing tests, unhandled edge cases, security
     concerns, and breaking changes.
   - **Open discussion points**: any unresolved threads worth resolving before merge.

## Read-only guardrail (important)

This command can only **read** a merge request. If I ask you to edit the MR
description, post a comment, approve, or merge it, do **not** attempt it and do
**not** look for another tool to do it. Instead, remind me that this command is
strictly read-only and that I need to make that change myself in GitLab.
