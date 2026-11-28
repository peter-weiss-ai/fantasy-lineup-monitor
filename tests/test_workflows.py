"""CI least privilege: every workflow's token is read-only, checkout keeps no credentials, no risky triggers."""
import glob
import os
import re
import unittest

from helpers import ROOT

WORKFLOWS = sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.y*ml")))


def top_level_block(text: str, key: str):
    """The indented lines under a top-level `key:` (no YAML library needed), or None when it is absent."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.fullmatch(rf"{key}:\s*(#.*)?", line):
            block = []
            for body in lines[i + 1:]:
                if body.strip() and not body[0].isspace():
                    break
                if body.strip() and not body.strip().startswith("#"):
                    block.append(body.strip())
            return block
        if re.match(rf"{key}:\s*\S", line):
            return [line.split(":", 1)[1].strip()]  # inline form, e.g. `permissions: read-all`
    return None


def checkout_steps(text: str):
    """Each actions/checkout step as the list of its lines, so its `with:` settings can be read."""
    lines = text.splitlines()
    steps = []
    for i, line in enumerate(lines):
        if re.search(r"uses:\s*actions/checkout@", line):
            indent = len(line) - len(line.lstrip(" -"))
            step = [line.strip()]
            for body in lines[i + 1:]:
                if body.strip() and (len(body) - len(body.lstrip(" ")) < indent or body.lstrip().startswith("-")):
                    break
                step.append(body.strip())
            steps.append(step)
    return steps


@unittest.skipUnless(WORKFLOWS, "no .github/workflows folder in this copy")
class WorkflowPermissionsTest(unittest.TestCase):
    def read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_every_workflow_sets_a_read_only_token_at_the_top_level(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=os.path.basename(path)):
                self.assertEqual(top_level_block(self.read(path), "permissions"), ["contents: read"])

    def test_no_job_widens_the_token(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=os.path.basename(path)):
                self.assertNotRegex(self.read(path), r"(?m)^\s+\S[^:\n]*:\s*write\b")
                self.assertNotRegex(self.read(path), r"(?m)\b(write-all|read-all)\b")

    def test_checkout_does_not_leave_the_token_in_git_config(self):
        for path in WORKFLOWS:
            steps = checkout_steps(self.read(path))
            with self.subTest(workflow=os.path.basename(path)):
                self.assertTrue(steps, "expected a checkout step")
                for step in steps:
                    self.assertIn("persist-credentials: false", step)

    def test_no_trigger_runs_untrusted_code_with_secrets(self):
        for path in WORKFLOWS:
            text = self.read(path)
            with self.subTest(workflow=os.path.basename(path)):
                self.assertNotIn("pull_request_target", text)
                self.assertNotIn("workflow_run", text)
                self.assertNotIn("secrets.", text)

    def test_the_parsers_see_a_missing_or_widened_block(self):
        # The checks above are only as good as these two helpers, so pin them on known-bad text.
        self.assertIsNone(top_level_block("on:\n  push:\njobs:\n  t:\n    permissions:\n      contents: read\n",
                                          "permissions"))
        self.assertEqual(top_level_block("permissions: write-all\njobs: {}\n", "permissions"), ["write-all"])
        self.assertEqual(top_level_block("permissions:\n  contents: write\njobs:\n", "permissions"),
                         ["contents: write"])
        bare = "steps:\n  - uses: actions/checkout@v4\n  - uses: actions/setup-python@v5\n    with:\n" \
               "      persist-credentials: false\n"
        self.assertEqual(checkout_steps(bare), [["- uses: actions/checkout@v4"]])  # the next step's setting
        safe = "steps:\n  - uses: actions/checkout@v4\n    with:\n      persist-credentials: false\n  - run: x\n"
        self.assertEqual(checkout_steps(safe),
                         [["- uses: actions/checkout@v4", "with:", "persist-credentials: false"]])


if __name__ == "__main__":
    unittest.main()
