# gitlab-reader

Read-only GitLab reader for Claude Code. One skill, `gitlab`, that Claude calls on its own for GitLab issue,
work item and merge request links, refs such as `group/repo!219` / `group/repo#186`, and "what is my GitLab
work" questions, "is it deployed?" and pipeline links. It fetches with `scripts/gitlab.py` (HTTP GET only, standard library only), masks secrets,
downloads attached images and writes Markdown under `.claude/gitlab/` for Claude to read.

Needs `GITLAB_URL` and `GITLAB_TOKEN` (`read_api` scope) in the environment, Python 3.8+ and GitLab 15.7+.

Install, configuration and usage: see the
[repository README](https://github.com/komekovv/claude-gitlab-reader#readme).
