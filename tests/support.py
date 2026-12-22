"""A throwaway project to run the gate scripts in, as a user would."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "code-quality" / "scripts"

LCOV_FULL = "SF:{0}\nDA:1,1\nBRDA:1,0,0,1\nBRDA:1,0,1,2\nend_of_record\n"
LCOV_GAPS = "SF:{0}\nDA:1,1\nDA:2,0\nDA:3,0\nDA:7,0\nBRDA:1,0,0,1\nBRDA:1,0,1,-\nend_of_record\n"


class Project(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.write(".gitignore", "out/\n")

    def write(self, name, text="code\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text))
        return name

    def run_script(self, *args, script="strict_gate.py"):
        done = subprocess.run(
            [sys.executable, "-B", SCRIPTS / script, *args], cwd=self.root, capture_output=True, text=True, check=False
        )
        self.output = done.stdout + done.stderr
        return done.returncode

    def coverage(self, text, *args, name="out/report"):
        return self.run_script("--coverage", self.write(name, text), *args)

    def mutation(self, text, *args, name="out/mutants"):
        return self.run_script("--mutation", self.write(name, text), *args)

    def assert_gap(self, code, *expected):
        self.assertEqual(code, 1, self.output)
        for text in expected:
            self.assertIn(text, self.output)

    def assert_clean(self, code):
        self.assertEqual(code, 0, self.output)
        self.assertIn("strict gate: OK", self.output)

    def assert_unusable(self, code, expected):
        self.assertEqual(code, 2, self.output)
        self.assertIn(expected, self.output)
