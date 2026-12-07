"""Results staleness warning in the report header.

A results.json records the harness commit that produced it. Rendering
that file after the harness has moved on must warn in the header that
the numbers do not describe the current checkout, instead of letting
them be quoted as if they did.
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness.run_eval import (ROOT, render_report,
                                  results_staleness_warning, run)


def _git(*args, cwd):
    return subprocess.run(["git", "-C", cwd] + list(args),
                          capture_output=True, text=True, check=True)


def _make_repo(tmp, commits=2):
    """A throwaway repo with `commits` commits; returns their hashes.

    A local repo keeps the ancestor test independent of the real
    checkout's history, which a shallow CI clone does not have.
    """
    _git("init", "-q", cwd=tmp)
    heads = []
    for i in range(commits):
        with open(os.path.join(tmp, "file.txt"), "w") as f:
            f.write(f"version {i}\n")
        _git("add", "file.txt", cwd=tmp)
        _git("-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", f"commit {i}", cwd=tmp)
        heads.append(_git("rev-parse", "HEAD", cwd=tmp).stdout.strip())
    return heads


class TestResultsStaleness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1, seed=42)

    def _res_with_commit(self, commit):
        res = copy.deepcopy(self.res)
        res["provenance"]["harness_commit"] = commit
        res["provenance"]["harness_dirty"] = False
        return res

    def test_fresh_results_have_no_staleness_warning(self):
        # A just-run result records the current HEAD.
        self.assertIsNone(results_staleness_warning(self.res))
        self.assertNotIn("Stale results", render_report(self.res))

    def test_older_recorded_commit_warns_numbers_predate(self):
        with tempfile.TemporaryDirectory() as tmp:
            older, current = _make_repo(tmp)
            res = self._res_with_commit(older)
            # Round-trip through JSON, as rendering a saved
            # results.json does.
            path = os.path.join(tmp, "results.json")
            with open(path, "w") as f:
                json.dump(res, f)
            with open(path) as f:
                loaded = json.load(f)
            report = render_report(loaded, repo_root=tmp)
            self.assertIn(
                f"⚠ Stale results: recorded harness commit `{older}` "
                f"differs from the current checkout `{current}` — "
                f"these numbers predate the current harness; "
                f"re-run the eval before quoting them.", report)
            # Header: after the provenance line, before the headline.
            self.assertLess(report.index("Provenance:"),
                            report.index("Stale results"))
            self.assertLess(report.index("Stale results"),
                            report.index("## Headline results"))

    def test_unknown_recorded_commit_warns_without_claiming_predate(self):
        # A commit this repo does not know cannot be shown to be an
        # ancestor, so the warning must not claim the numbers predate
        # the current harness — only that it did not produce them.
        res = self._res_with_commit("0" * 40)
        report = render_report(res)
        self.assertIn("⚠ Stale results", report)
        self.assertIn("these numbers were not produced by the current "
                      "harness", report)
        self.assertNotIn("predate the current harness", report)

    def test_abbreviated_current_commit_does_not_warn(self):
        head = _git("rev-parse", "HEAD", cwd=ROOT).stdout.strip()
        res = self._res_with_commit(head[:7])
        self.assertIsNone(results_staleness_warning(res))
        self.assertNotIn("Stale results", render_report(res))

    def test_unknown_recorded_commit_does_not_warn(self):
        # Provenance already renders this as "unknown"; staleness
        # cannot be established from an unknown commit.
        res = self._res_with_commit(None)
        res["provenance"]["harness_dirty"] = None
        self.assertIsNone(results_staleness_warning(res))
        self.assertNotIn("Stale results", render_report(res))

    def test_results_without_provenance_do_not_warn(self):
        res = copy.deepcopy(self.res)
        del res["provenance"]
        self.assertIsNone(results_staleness_warning(res))
        self.assertNotIn("Stale results", render_report(res))

    def test_non_git_checkout_does_not_warn(self):
        # No current HEAD to compare against: degrade, don't crash.
        with tempfile.TemporaryDirectory() as tmp:
            res = self._res_with_commit("0" * 40)
            self.assertIsNone(
                results_staleness_warning(res, repo_root=tmp))
            self.assertNotIn(
                "Stale results", render_report(res, repo_root=tmp))


if __name__ == "__main__":
    unittest.main()
