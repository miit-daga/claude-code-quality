"""Tests for mutation_score.py, the project-wide mutation gate."""

import unittest

from support import Project


class MutationScore(Project):
    """The project-wide gate reads the same reports."""

    def score(self, statuses, *args):
        rows = [{"status": s} for s in statuses]
        self.write("out/m.json", {"files": {"a.ts": {"mutants": rows}}})
        return self.run_script("out/m.json", *args, script="mutation_score.py")

    def assert_result(self, code, expected_code, *texts):
        self.assertEqual(code, expected_code, self.output)
        for text in texts:
            self.assertIn(text, self.output)

    def test_counts_and_default_threshold(self):
        code = self.score(["Killed"] * 3 + ["Timeout", "Survived", "NoCoverage", "NoCoverage", "Ignored"])
        counts = "killed=4 survived=1 no_coverage=2 excluded=1  covered score=80.0% total score=57.1%"
        self.assert_result(code, 0, counts, "mutation_score: OK")
        self.assert_result(self.score(["Killed"] * 7 + ["Survived"] * 2), 1, "77.8% < 80%", "mutation_score: FAIL")

    def test_total_threshold_and_survivor_cap(self):
        statuses = ["Killed"] * 9 + ["Survived"] + ["NoCoverage"] * 2
        self.assert_result(self.score(statuses, "--min-total", "75"), 0)
        self.assert_result(self.score(statuses, "--min-total", "76"), 1, "total score 75.0% < 76%")
        self.assert_result(self.score(statuses, "--max-survived", "1"), 0)
        self.assert_result(self.score(statuses, "--max-survived", "0"), 1, "1 survived > 0")

    def test_only_untested_mutants_fail_and_no_mutants_pass(self):
        self.assert_result(self.score(["NoCoverage"]), 1, "no covered mutants: 1", "covered score=n/a")
        self.assert_result(self.score([], "--min-total", "50"), 0, "covered score=n/a total score=n/a")

    def test_reports_with_totals_only(self):
        mutmut = {"killed": 8, "timeout": 1, "survived": 1, "no_tests": 4, "skipped": 2, "suspicious": 3, "segfault": 5}
        cargo = {"caught": 8, "timeout": 1, "missed": 1, "unviable": 6}
        cases = {
            "mutmut: killed=9 survived=1 no_coverage=4 excluded=10": mutmut,
            "mutmut: killed=1 survived=0 no_coverage=0 excluded=0": {"killed": 1, "survived": 0},
            "cargo-mutants: killed=9 survived=1 no_coverage=0 excluded=6": cargo,
            "cargo-mutants: killed=1 survived=0 no_coverage=0 excluded=0": {"caught": 1, "missed": 0},
        }
        for expected, report in cases.items():
            with self.subTest(expected):
                self.write("out/m.json", report)
                self.assert_result(self.run_script("out/m.json", script="mutation_score.py"), 0, expected)

    def test_pit_and_gremlins(self):
        self.write("out/m.xml", "<mutations><mutation status='KILLED'/><mutation status='MEMORY_ERROR'/></mutations>")
        self.assert_result(self.run_script("out/m.xml", script="mutation_score.py"), 0, "PIT: killed=2 survived=0")
        rows = [{"status": s} for s in ("KILLED", "LIVED", "NOT COVERED")]
        self.write("out/m.json", {"files": [{"file_name": "a.go", "mutations": rows}]})
        code = self.run_script("out/m.json", script="mutation_score.py")
        self.assert_result(code, 1, "gremlins: killed=1 survived=1 no_coverage=1", "covered score 50.0% < 80%")

    def test_unknown_reports(self):
        for report in ({"x": 1}, {"killed": 1}, {"caught": 1}):
            with self.subTest(report):
                self.write("out/m.json", report)
                self.assert_result(self.run_script("out/m.json", script="mutation_score.py"), 2, "unrecognised")


if __name__ == "__main__":
    unittest.main()
