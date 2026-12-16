"""No grader files, Docker engine, network access or model are needed here."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prcrew.experiments import compare, docker_oracle, pass_at_k, progress_level


class ComparisonTests(unittest.TestCase):
    def test_pass_at_k_without_replacement(self):
        self.assertAlmostEqual(pass_at_k(5, 2, 2), 0.7)
        self.assertEqual(pass_at_k(5, 0, 5), 0)
        self.assertEqual(pass_at_k(5, 2, 4), 1)
        with self.assertRaises(ValueError):
            pass_at_k(3, 2, 4)

    def test_milestones_are_cumulative(self):
        for i in range(5):
            self.assertEqual(progress_level(*([True] * i + [False] * (4 - i))), i)
        self.assertEqual(progress_level(True, False, True, True), 1)
        self.assertEqual(progress_level(True, True, True), 3)

    def test_inference_finishes_before_grading(self):
        calls = []

        def run(name, index):
            calls.append(name)
            return dict(
                located=True,
                valid_patch=True,
                public_passed=index != 3,
                trace=f"{name}{index}",
                prompt="untrusted",
            )

        def oracle(row):
            self.assertEqual(calls, list("ABBAAB"))
            self.assertTrue(row["public_passed"])
            return row["trace"] == "B1"

        report = compare(run, repeats=3, oracle=oracle)["configurations"]
        self.assertEqual(report["A"]["progress_histogram"]["3"], 2)
        self.assertEqual(report["B"]["progress_histogram"]["4"], 1)
        self.assertEqual(report["A"]["oracle_pass_at_k"]["3"], 0)
        self.assertAlmostEqual(report["B"]["oracle_pass_at_k"]["1"], 1 / 3)
        self.assertAlmostEqual(report["A"]["public_pass_at_k"]["1"], 2 / 3)
        self.assertNotIn("prompt", report["A"]["trials"][0])

    def test_missing_grades_are_not_failures(self):
        def runner(name, i):
            return dict(located=True, valid_patch=True, public_passed=True, oracle_passed=None)

        summary = compare(runner, repeats=1)["configurations"]["A"]
        self.assertIsNone(summary["oracle_pass_at_k"])
        self.assertEqual(summary["public_pass_at_k"], {"1": 1.0})
        with self.assertRaises(ValueError):
            compare(runner, configurations=("A", "A"))
        with self.assertRaises(ValueError):
            compare(runner, repeats=1, ks=[2])


@patch("prcrew.experiments.shutil.which", return_value="/bin/docker")
@patch("prcrew.experiments.subprocess.run")
class DockerOracleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.candidate = Path(tmp.name) / "candidate"
        self.grader = Path(tmp.name) / "grader"
        self.candidate.mkdir()
        self.grader.mkdir()
        self.argv = ["python", "example.py", "--issue", "1"]

    def test_two_read_only_mounts_and_no_output(self, run, which):
        run.return_value.returncode = 0
        self.assertTrue(docker_oracle(self.candidate, self.grader, self.argv))
        args = run.call_args.args[0]
        self.assertEqual(args[-len(self.argv) :], self.argv)
        self.assertIn("--network=none", args)
        self.assertIn("--read-only", args)
        self.assertEqual(sum(a.endswith(",readonly") for a in args), 2)
        self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
        run.return_value.returncode = 1
        self.assertFalse(docker_oracle(self.candidate, self.grader, self.argv))
        run.return_value.returncode = 125
        with self.assertRaises(RuntimeError):
            docker_oracle(self.candidate, self.grader, self.argv)

    def test_no_host_fallback_or_overlapping_mounts(self, run, which):
        with self.assertRaises(ValueError):
            docker_oracle(self.candidate, self.candidate.parent, self.argv)
        which.return_value = None
        with self.assertRaises(RuntimeError):
            docker_oracle(self.candidate, self.grader, self.argv)
        run.assert_not_called()

    def test_timeout_removes_only_this_container(self, run, which):
        run.side_effect = [subprocess.TimeoutExpired("docker", 1), None]
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            docker_oracle(self.candidate, self.grader, self.argv)
        first, second = [call.args[0] for call in run.call_args_list]
        self.assertEqual(second, ["/bin/docker", "rm", "-f", first[first.index("--name") + 1]])
