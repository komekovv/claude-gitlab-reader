---
description: Fetch the GitLab issues and merge requests assigned to me and summarize them, grouped by project.
argument-hint: "[group/repo | issue-or-MR URL] [--state opened|closed|all] [--label <name>] [--no-mrs] [--images|--no-images] [--out <path>]"
allowed-tools: Bash(python:*), Bash(python3:*), Read
---

Fetch my assigned GitLab work and give me a scannable summary.

## Steps

1. Run the fetcher, passing my arguments straight through. The script ships with
   this plugin, so resolve it via `${CLAUDE_PLUGIN_ROOT}`:

   ```
   python "${CLAUDE_PLUGIN_ROOT}/scripts/gitlab_tasks.py" $ARGUMENTS
   ```

   (If `python` is not found, use `python3`.) The script reads `GITLAB_URL` and
   `GITLAB_TOKEN` from the environment and writes the result to `.claude/TASKS.md`
   in the current project (or the `--out` path if I gave one). It only ever
   performs HTTP GET requests.

2. If the script prints an error about a missing environment variable or a
   401/404, relay it to me plainly and stop — do not guess credentials.

3. Read the generated `.claude/TASKS.md`.

4. **Images:** if the script's output says it downloaded images (they live in a
   `gitlab-images/` folder next to `TASKS.md`), the Markdown links now point at
   those local files (e.g. `![...](gitlab-images/186-....png)`). **Read each of
   those image files** so you can actually see the screenshots/mockups, and factor
   what they show into your summary — task descriptions here often carry design
   mockups that matter.

5. Give me a short, scannable summary **grouped by project**. For each item
   include its title, a clickable web link, state, and any due date or labels
   that matter. Call out anything overdue, high-priority, or blocked. For merge
   requests, note the source → target branch and whether it is a draft. If an item
   has mockup images, describe what they depict. Keep it tight — I want to triage
   quickly, not read the whole file back.

## Notes

- Argument is optional and auto-detected: nothing = everything assigned to me;
  `group/repo` = just that project; a full issue/MR URL = that one item expanded
  with its discussion.
- **Images** are downloaded automatically for a single item (full URL). For list
  queries they are off by default (a list can reference many); pass `--images` to
  turn them on, or `--no-images` to skip them for a single item.
- This command is read-only. It never creates, edits, or closes anything in GitLab.
