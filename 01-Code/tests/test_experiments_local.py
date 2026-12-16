"""Verify the optional local path without asking CI to download model weights."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prcrew.local import _terms, download, expand_query


class LocalTests(unittest.TestCase):
    def test_terms_have_bounded_lexical_content(self):
        self.assertEqual(
            _terms("Python retry(), retry, MAX_RETRIES # count"), "retry max_retries count"
        )
        self.assertEqual(len(_terms(" ".join(f"name{i}" for i in range(15))).split()), 10)

    @patch("prcrew.local.urllib.request.urlopen")
    def test_missing_or_modified_model_fails_offline(self, urlopen):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            with self.assertRaises(FileNotFoundError):
                expand_query("question", folder)
            (folder / "tokenizer.json").write_text("truncated")
            with self.assertRaisesRegex(ValueError, "checksum"):
                download(folder)
            with self.assertRaisesRegex(ValueError, "checksum"):
                expand_query("question", folder)
            with self.assertRaises(ValueError):
                expand_query("question", folder, max_new_tokens=65)
        urlopen.assert_not_called()

    @unittest.skipUnless(os.getenv("PRCREW_TEST_SMOLLM"), "set PRCREW_TEST_SMOLLM for real CPU run")
    def test_real_offline_model(self):
        terms = expand_query(
            "A failed task never retries despite retries=2", Path(os.environ["PRCREW_TEST_SMOLLM"])
        )
        self.assertGreater(len(terms), 0)
        self.assertLessEqual(len(terms.split()), 10)
