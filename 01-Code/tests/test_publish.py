"""Exercise a local git checkout, but replace all network requests."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prcrew.publish import fetch_issue, publish_pr
from prcrew.workspace import stage


def fork_responses():
    return [
        {"id": 1},
        {
            "owner": {"id": 1},
            "full_name": "me/fork",
            "fork": True,
            "permissions": {"push": True},
        },
    ]


@patch("prcrew.publish._api")
class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.file = self.repo / "example.py"
        self.file.write_text("# old\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD")
        self.file.write_text("# reviewed fix\n")
        self.commit()

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            cwd=self.repo,
            text=True,
            env={
                "PATH": os.environ["PATH"],
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_ALLOW_PROTOCOL": "",
            },
        ).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "local test")

    def test_dry_run_does_not_contact_github(self, api):
        plan = publish_pr(self.repo, 5, fork="me/fork")
        self.assertFalse(plan["published"])
        self.assertEqual(plan["files"], ["example.py"])
        self.assertNotIn("reviewed fix", str(plan))
        api.assert_not_called()

    def test_local_staging_keeps_trusted_clone_clean(self, api):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            checkout, patch = directory / "review", directory / "change.patch"
            patch.write_text(
                "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-# reviewed fix\n+# proposed\n"
            )
            commit = stage(self.repo, patch, checkout)
            plan = publish_pr(checkout, 3, fork="me/fork")
            self.assertEqual(plan["source_commit"], commit)
            self.assertEqual(plan["files"], ["example.py"])
            self.assertEqual(self.file.read_text(), "# reviewed fix\n")
            self.assertEqual(self.git("status", "--porcelain"), "")
            api.assert_not_called()

    def test_refuse_wrong_owner(self, api):
        responses = fork_responses()
        responses[1]["owner"]["id"] = 2
        api.side_effect = responses
        with self.assertRaisesRegex(ValueError, "personal fork"):
            publish_pr(self.repo, 5, fork="me/fork", confirm=True)
        for call in api.call_args_list:
            self.assertEqual(len(call.args), 1)

    def test_refuse_stale_parent_before_writes(self, api):
        api.side_effect = [*fork_responses(), {"commit": {"sha": "stale"}}]
        with self.assertRaisesRegex(ValueError, "base revision"):
            publish_pr(self.repo, 5, fork="me/fork", confirm=True)
        self.assertEqual(api.call_count, 3)

    def test_create_branch_and_draft_only_on_fork(self, api):
        api.side_effect = [
            *fork_responses(),
            {"commit": {"sha": self.base, "commit": {"tree": {"sha": "base-tree"}}}},
            {"sha": "new-tree"},
            {"sha": "new-commit"},
            {},
            {"html_url": "https://github.com/me/fork/pull/7"},
        ]
        result = publish_pr(self.repo, 5, fork="me/fork", confirm=True)
        self.assertTrue(result["published"])
        self.assertEqual(result["remote_commit"], "new-commit")
        tree, commit, ref, pr = [call.args for call in api.call_args_list[3:]]
        self.assertEqual(tree[1]["tree"][0]["content"], "# reviewed fix\n")
        self.assertEqual(commit[1]["parents"], [self.base])
        self.assertEqual(ref[1]["ref"], f"refs/heads/{result['branch']}")
        self.assertEqual(pr[0], "repos/me/fork/pulls")
        self.assertTrue(pr[1]["draft"])
        self.assertEqual(pr[1]["base"], "main")

    def test_dirty_hidden_and_invalid_paths_are_local_failures(self, api):
        (self.repo / ".env").write_text("fixture")
        with self.assertRaisesRegex(ValueError, "clean checkout"):
            publish_pr(self.repo, 1, fork="me/fork", confirm=True)
        self.commit()
        with self.assertRaisesRegex(ValueError, "sensitive"):
            publish_pr(self.repo, 1, fork="me/fork", confirm=True)
        with self.assertRaises(ValueError):
            publish_pr(self.repo, 1, fork="../../x", confirm=True)
        api.assert_not_called()

    def test_fetch_treats_text_as_data(self, api):
        api.side_effect = [
            *fork_responses(),
            {"number": 3, "title": "Title", "body": "literal $(example)"},
        ]
        self.assertEqual(fetch_issue("me/fork", 3), "# Title\n\nliteral $(example)\n")
        self.assertEqual(api.call_args.args, ("repos/me/fork/issues/3",))

    def test_sensitive_content_stays_local(self, api):
        self.file.write_text("# -----BEGIN " + "PRIVATE KEY-----\n")
        self.commit()
        with self.assertRaisesRegex(ValueError, "sensitive content"):
            publish_pr(self.repo, 1, fork="me/fork", confirm=True)
        api.assert_not_called()
