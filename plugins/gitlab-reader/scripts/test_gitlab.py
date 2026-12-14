"""Offline self-checks for gitlab.py. Run from this folder: python -m unittest test_gitlab"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gitlab as g  # noqa: E402


class ParseRef(unittest.TestCase):
    def test_references(self):
        cases = {
            "": ("mine", None, None),
            "core/tmcars/tmcars-web": ("project", "core/tmcars/tmcars-web", None),
            "https://git.example/core/web": ("project", "core/web", None),
            "https://git.example/core/web/-/issues/42": ("task", "core/web", 42),
            "https://git.example/core/web/-/work_items/186": ("task", "core/web", 186),
            "https://git.example/core/web/-/merge_requests/219/diffs": ("mr", "core/web", 219),
            "core/web!7": ("mr", "core/web", 7),
            "core/web#7": ("task", "core/web", 7),
            "https://git.example/core/web/-/pipelines/4193": ("pipeline", "core/web", 4193),
        }
        for ref, expected in cases.items():
            self.assertEqual(g.parse_ref(ref), expected, ref)

    def test_ambiguous_reference_exits(self):
        for ref in ("core/web 7", "https://git.example/core/web/-/jobs/5"):
            with self.assertRaises(SystemExit, msg=ref):
                g.parse_ref(ref)


class MaskSecrets(unittest.TestCase):
    def test_known_token_formats(self):
        self.assertEqual(g.mask_secrets("t glpat-AbCdEfGhIjKlMnOpQrSt.01.xyz end"),
                         ("t [MASKED:gitlab-token] end", 1))

    def test_quoted_value_masked_key_kept(self):
        self.assertEqual(g.mask_secrets('const API_KEY = "live_12345678";'),
                         ('const API_KEY = "[MASKED:secret]";', 1))

    def test_ordinary_code_untouched(self):
        for code in ("const token = getToken();", "password: string", "Bearer token", 'token: "abc"'):
            self.assertEqual(g.mask_secrets(code), (code, 0), code)

    def test_private_key_and_url_credentials(self):
        key = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(g.mask_secrets(key), ("[MASKED:private-key]", 1))
        self.assertEqual(g.mask_secrets("postgres://app:s3cret@db:5432/x")[0],
                         "postgres://app:[MASKED:url-credentials]@db:5432/x")

    def test_no_double_masking(self):
        self.assertEqual(g.mask_secrets('token = "glpat-AbCdEfGhIjKlMnOpQrSt"'),
                         ('token = "[MASKED:gitlab-token]"', 1))

    def test_config_file_values(self):
        diff = "+DB_PASSWORD=abc123\n+API_TOKEN=${FROM_ENV}\n  jwt-secret: hunter22\n+name: web"
        out, count = g.mask_secrets(diff, g.CONFIG_SECRET_PATTERNS)
        self.assertEqual(count, 2)
        self.assertIn("+DB_PASSWORD=[MASKED:secret]", out)
        self.assertIn("jwt-secret: [MASKED:secret]", out)
        self.assertIn("${FROM_ENV}", out)
        self.assertTrue(g.CONFIG_FILE_RE.search("deploy/app/.env.prod"))
        self.assertFalse(g.CONFIG_FILE_RE.search("src/env.ts"))


class EmbedText(unittest.TestCase):
    def test_headings_demoted_but_code_untouched(self):
        text = "## Maksat\n```bash\n# comment\n```\n#hashtag"
        self.assertEqual(g._demote(text, 5), "###### Maksat\n```bash\n# comment\n```\n#hashtag")

    def test_short_text_closes_open_code_block(self):
        text = "intro\n```\n" + "line\n" * 200 + "```"
        short = g._text(text, short=True)
        self.assertEqual(short.count("```") % 2, 0)
        self.assertIn("shortened", short)


class FakeGitLab:
    def __init__(self, data):
        self.data, self.paths = data, []

    def get_bytes(self, path):
        self.paths.append(path)
        return self.data


class LocalizeUploads(unittest.TestCase):
    LINK = "![s](/uploads/4368e775abe04fbd3ee16176d0e6768a/image.png)"

    def test_link_rewritten_and_file_saved(self):
        with tempfile.TemporaryDirectory() as out:
            md_dir = os.path.join(out, "task")
            gl = FakeGitLab(b"PNG")
            text, saved = g.localize_uploads(gl, self.LINK, 83, "web-186", os.path.join(md_dir, "images"), md_dir)
            self.assertEqual(text, "![s](images/web-186-4368e775-image.png)")
            self.assertEqual(gl.paths, ["/projects/83/uploads/4368e775abe04fbd3ee16176d0e6768a/image.png"])
            with open(saved[0], "rb") as fh:
                self.assertEqual(fh.read(), b"PNG")

    def test_failed_download_keeps_link(self):
        self.assertEqual(g.localize_uploads(FakeGitLab(None), self.LINK, 83, "x", "unused", "."),
                         (self.LINK, []))


class CleanLog(unittest.TestCase):
    def test_colours_sections_and_secrets_removed(self):
        raw = (b"\x1b[0Ksection_start:1700:step_script\r\x1b[0K\x1b[32;1mExecuting step\x1b[0;m\n"
               b"$ export DB_PASSWORD=hunter22\n"
               b"Downloading 10%\rDownloading 100%\r\n"
               b"\x1b[0Ksection_end:1700:step_script\r\x1b[0K\n"
               b"\x1b[31;1mERROR: Job failed: exit code 1\x1b[0;m\n")
        text, masked = g.clean_log(raw)
        self.assertEqual(text, "Executing step\n$ export DB_PASSWORD=[MASKED:secret]\n"
                               "Downloading 100%\nERROR: Job failed: exit code 1")
        self.assertEqual(masked, 1)

    def test_tail_plus_earlier_error_lines(self):
        lines = [b"line %d" % i for i in range(200)]
        lines[50] = b"2026-12-04T11:33:24.378896Z 01O npm ERR! build failed"
        text, _ = g.clean_log(b"\n".join(lines), tail=3)
        self.assertEqual(text, "# error lines earlier in the log:\nnpm ERR! build failed\n"
                               "# last 3 lines:\nline 197\nline 198\nline 199")

    def test_runner_token_in_log_masked(self):
        text, masked = g.clean_log(b"Uploading artifacts... 201 Created id=7026 token=69_RmnxNc")
        self.assertEqual((text, masked), ("Uploading artifacts... 201 Created id=7026 token=[MASKED:secret]", 1))


class FakeApi:
    """get_optional answers from canned responses keyed by path; merge_base by the refs pair."""

    def __init__(self, jobs, contained=(), broken=()):
        self.jobs, self.contained, self.broken, self.calls = jobs, set(contained), set(broken), []

    def get_optional(self, path, params=None):
        self.calls.append(path)
        if path.endswith("/jobs"):
            return self.jobs
        pipeline_sha = params["refs[]"][1]
        if pipeline_sha in self.broken:
            return None
        return {"id": "m1" if pipeline_sha in self.contained else "other"}


def _job(ref, sha, status="success", tag=True, created="2026-12-12T10:00:00.000Z", name="deploy-app-tag"):
    return {"stage": "deploy", "name": name, "status": status, "ref": ref, "tag": tag,
            "created_at": created, "finished_at": created, "web_url": f"https://ci/{ref}",
            "pipeline": {"sha": sha}}


class DeployStatus(unittest.TestCase):
    MR = {"state": "merged", "merge_commit_sha": "m1", "sha": "head", "target_branch": "development",
          "merged_at": "2026-12-11T09:00:00.000Z"}

    def test_first_tag_that_contains_the_commit(self):
        jobs = [_job("1.2.9", "t9", created="2026-12-13T10:00:00Z"), _job("1.2.8", "t8"),
                _job("1.2.7", "t7", created="2026-12-11T10:00:00Z"),
                _job("1.2.6", "t6", created="2026-12-10T10:00:00Z")]  # before the merge: never checked
        api = FakeApi(jobs, contained={"t8", "t9"})
        out = g.deploy_status(api, 5, self.MR)
        self.assertIn("yes, first with tag `1.2.8`", out)
        self.assertEqual(len(api.calls), 3)  # jobs + 1.2.7 + 1.2.8

    def test_merged_but_not_in_any_tag(self):
        jobs = [_job("1.2.7", "t7"), _job("development", "d1", status="manual", tag=False,
                                         name="deploy-app-development")]
        out = g.deploy_status(FakeApi(jobs, contained={"d1"}), 5, self.MR)
        self.assertIn("not yet; none of the 1 successful tag deploy(s)", out)
        self.assertIn("Branch `development`:** `deploy-app-development` is manual", out)

    def test_not_merged_needs_no_calls(self):
        api = FakeApi([])
        self.assertIn("not merged (state: opened)", g.deploy_status(api, 5, {"state": "opened"}))
        self.assertEqual(api.calls, [])

    def test_full_window_newer_than_the_merge_is_not_called_first(self):
        jobs = [_job(f"1.{n}", f"t{n}", created=f"2026-12-{12 + n % 2}T10:00:00Z") for n in range(100)]
        out = g.deploy_status(FakeApi(jobs, contained={"t1"}), 5, self.MR)
        self.assertIn("yes, with tag `1.1`", out)
        self.assertIn("may have shipped earlier", out)

    def test_failed_lookups_reported(self):
        out = g.deploy_status(FakeApi([_job("1.2.8", "t8")], broken={"t8"}), 5, self.MR)
        self.assertIn("may be incomplete", out)


class LinkedMergeRequests(unittest.TestCase):
    MERGED = dict(DeployStatus.MR, references={"full": "core/crm-frontend!304"}, title="feat: x",
                  web_url="https://git/mr/304", project_id=62)

    def test_each_mr_checked_in_its_own_project(self):
        api = FakeApi([_job("1.3.8", "t8")], contained={"t8"})
        out = g.render_linked_mrs(api, [self.MERGED])
        self.assertIn("### `core/crm-frontend!304`: feat: x", out)
        self.assertIn("yes, first with tag `1.3.8`", out)
        self.assertEqual(api.calls[0], "/projects/62/jobs")

    def test_task_without_merge_requests(self):
        self.assertEqual(g.render_linked_mrs(FakeApi([]), []), "_(no linked merge requests)_")

    def test_failed_lookup_does_not_stop_the_task(self):
        class TaskApi(FakeApi):
            def get(self, path, params=None):
                return {"title": "Cashboxes", "references": {"full": "core/crm#166"}, "state": "opened"}, {}

            def get_optional(self, path, params=None):
                return None  # e.g. an old GitLab without related_merge_requests

        args = type("Args", (), {"deploy": True, "images": None})()
        with tempfile.TemporaryDirectory() as out:
            markdown, path, _, _ = g.build_task(TaskApi([]), "core/crm", 166, args, out)
        self.assertIn("_(no linked merge requests)_", markdown)
        self.assertTrue(path.endswith(os.path.join("task", "crm-166-deploy.md")))


if __name__ == "__main__":
    unittest.main()
