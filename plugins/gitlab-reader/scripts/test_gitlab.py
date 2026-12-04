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
        }
        for ref, expected in cases.items():
            self.assertEqual(g.parse_ref(ref), expected, ref)

    def test_ambiguous_reference_exits(self):
        for ref in ("core/web 7", "https://git.example/core/web/-/pipelines/5"):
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


if __name__ == "__main__":
    unittest.main()
