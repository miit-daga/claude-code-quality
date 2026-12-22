"""Tests for strict_gate.py and the parsers it uses. Run: python3 -m unittest discover tests

The report samples follow real output of the named tools, cut down to the lines that matter.
"""

import unittest

from support import LCOV_FULL, LCOV_GAPS, Project

KOTLIN = "// header\npackage com.acme.core\n\nfun fee() = 1\n"


def jacoco(name, line, package="com/acme/core"):
    return f'<package name="{package}"><sourcefile name="{name}">{line}</sourcefile></package>'


def cobertura(body, source="/ci/build", rates='line-rate="1" branch-rate="1"', filename="src/core/a.cs"):
    return (
        f"<coverage><sources><source>{source}</source></sources><packages><package><classes>"
        f'<class name="A" filename="{filename}" {rates}>{body}</class></classes></package></packages></coverage>'
    )


class Coverage(Project):
    def test_lcov_reports_lines_and_branches(self):
        self.write("src/core/a.ts")
        code = self.coverage(LCOV_GAPS.format("src/core/a.ts"), "--strict", "src/core/*")
        self.assert_gap(code, "src/core/a.ts: lines not covered: 2-3, 7\n", "at lines: 1 (1/2)", "2 problem(s)")

    def test_lcov_full_coverage_passes(self):
        self.write("src/core/a.ts")
        self.assert_clean(self.coverage(LCOV_FULL.format("src/core/a.ts"), "--strict", "src/core/*"))

    def test_gaps_outside_the_strict_files_are_ignored(self):
        self.write("src/core/a.ts")
        self.write("src/other.ts")
        text = LCOV_FULL.format("src/core/a.ts") + LCOV_GAPS.format("src/other.ts")
        self.assert_clean(self.coverage(text, "--strict", "src/core/*"))

    def test_lcov_files_joined_from_two_runs_are_merged(self):
        self.write("a.ts")
        first = "SF:a.ts\nDA:1,1\nDA:2,0\nBRDA:1,0,0,1\nBRDA:1,0,1,0\nend_of_record\n"
        second = "SF:a.ts\nDA:1,0\nDA:2,4\nBRDA:1,0,0,-\nBRDA:1,0,1,3\nend_of_record\n"
        self.assert_clean(self.coverage(first + second, "--strict", "a.ts"))

    def test_lcov_branch_names_with_commas(self):
        self.write("a.py")
        text = "SF:a.py\nDA:1,1\nBRDA:1,0,jump to f(a, b),1\nBRDA:1,0,jump to line 5,0\n"
        self.assert_gap(self.coverage(text, "--strict", "a.py"), "1 (1/2)")

    def test_lcov_line_checksums(self):
        self.write("a.ts")
        text = "SF:a.ts\nDA:1,1,Kx+9/w==\nDA:2,0,Zz\nBRDA:1,0,0,1\nend_of_record\n"
        self.assert_gap(self.coverage(text, "--strict", "a.ts"), "lines not covered: 2\n", "1 problem(s)")

    def test_cobertura_without_any_branch_data(self):
        self.write("src/core/a.cs")
        text = cobertura('<lines><line number="1" hits="1"/></lines>')
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "no branch data in this Cobertura report")

    def test_coverage_py_json(self):
        self.write("src/pkg/core/a.py")
        entry = {"missing_lines": [4], "missing_branches": [[2, 4]], "executed_branches": [[2, 3], [8, 9]]}
        report = {"meta": {"branch_coverage": True}, "files": {"src/pkg/core/a.py": entry}}
        self.assert_gap(self.coverage(report, "--strict", "src/pkg/core/*"), "covered: 4\n", "at lines: 2 (1/2)\n")

    def test_coverage_py_json_without_branch_measurement(self):
        self.write("a.py")
        report = {"meta": {"branch_coverage": False}, "files": {"a.py": {"missing_lines": []}}}
        self.assert_gap(self.coverage(report, "--strict", "a.py"), "no branch data in this coverage.py report")

    def test_report_without_branches_needs_lines_only(self):
        self.write("src/a.rs")
        text = "SF:/ci/work/src/a.rs\nDA:1,1\nend_of_record\n"
        self.assert_gap(self.coverage(text, "--strict", "src/*"), "no branch data")
        self.assert_clean(self.coverage(text, "--strict", "src/*", "--lines-only"))

    def test_cobertura_condition_coverage_and_docker_source_path(self):
        self.write("src/core/a.cs")
        body = '<lines><line number="3" hits="1" branch="True" condition-coverage="50% (1/2)"/><line number="4" hits="0"/></lines>'
        self.assert_gap(self.coverage(cobertura(body), "--strict", "src/core/*"), "covered: 4\n", "3 (1/2)")

    def test_cobertura_windows_paths(self):
        self.write("src/core/a.cs")
        body = '<lines><line number="3" hits="1" condition-coverage="100% (2/2)"/><line number="4" hits="0"/></lines>'
        text = cobertura(body, source="C:\\\\ci", filename="src\\core\\a.cs")
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "src/core/a.cs: lines not covered: 4")

    def test_cobertura_unused_setter_on_a_covered_line(self):
        """dotnet-coverage lists `{ get; set; }` as hit in the class and missed only in the method."""
        self.write("src/core/a.cs")
        body = (
            '<methods><method><lines><line number="6" hits="0"/></lines></method></methods>'
            '<lines><line number="6" hits="1" condition-coverage="100% (2/2)"/></lines>'
        )
        text = cobertura(body, rates='line-rate="0.5" branch-rate="1"')
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "lines not covered: 6")

    def test_cobertura_rates_reveal_gaps_without_a_line(self):
        """Istanbul leaves out branches on a statement's continuation lines."""
        self.write("src/core/a.cs")
        body = '<lines><line number="6" hits="1"/></lines>'
        text = cobertura(body, rates='line-rate="0.98" branch-rate="0.75"')
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "line coverage 98.0%", "branch coverage 75.0%")

    def test_cobertura_function_hits_do_not_fail_a_fully_covered_class(self):
        """Istanbul puts function hits in <methods>; the line itself did run."""
        self.write("src/core/a.cs")
        body = (
            '<methods><method><lines><line number="6" hits="0"/></lines></method></methods>'
            '<lines><line number="6" hits="1" condition-coverage="100% (2/2)"/></lines>'
        )
        self.assert_clean(self.coverage(cobertura(body), "--strict", "src/core/*"))

    def test_clover_from_istanbul_names_the_lines(self):
        self.write("web/src/a.ts")
        text = (
            '<coverage><project><file name="a.ts" path="/ci/web/src/a.ts">'
            '<metrics statements="2" coveredstatements="1" conditionals="4" coveredconditionals="3"/>'
            '<line num="1" count="1" type="cond" truecount="1" falsecount="1"/>'
            '<line num="2" count="1" type="cond" truecount="2" falsecount="0"/>'
            '<line num="3" count="0" type="stmt"/></file></project></coverage>'
        )
        self.assert_gap(self.coverage(text, "--strict", "web/src/*"), "covered: 3\n", "at lines: 1 (1/2)\n")

    def test_clover_from_phpunit_has_branch_totals_only(self):
        self.write("src/Bank.php")
        text = (
            '<coverage><project><file name="/ci/src/Bank.php"><line num="6" type="method" count="0"/>'
            '<line num="8" type="stmt" count="2"/>'
            '<metrics statements="1" coveredstatements="1" conditionals="7" coveredconditionals="3"/>'
            "</file></project></coverage>"
        )
        self.assert_gap(self.coverage(text, "--strict", "src/*"), "branch coverage 42.9%", "1 problem(s)")

    def test_clover_statement_totals_reveal_unlisted_lines(self):
        self.write("src/A.php")
        text = (
            '<coverage><project><file name="/ci/src/A.php">'
            '<metrics statements="4" coveredstatements="1" conditionals="2" coveredconditionals="2"/>'
            "</file></project></coverage>"
        )
        self.assert_gap(self.coverage(text, "--strict", "src/*"), "line coverage 25.0%")

    def test_go_block_starting_on_a_covered_line(self):
        self.write("core/a.go")
        text = "mode: atomic\nexample.com/app/core/a.go:3.20,4.12 2 5\nexample.com/app/core/a.go:4.12,4.30 1 0\n"
        self.assert_gap(self.coverage(text, "--strict", "core/*"), "core/a.go: lines not covered: 4\n")

    def test_go_blocks_repeated_per_package_and_empty_blocks(self):
        self.write("core/a.go")
        text = (
            "mode: atomic\nexample.com/app/core/a.go:3.20,5.2 2 0\nmode: atomic\n"
            "example.com/app/core/a.go:3.20,5.2 2 1\nexample.com/app/core/a.go:8.1,8.3 0 0\n"
        )
        self.assert_clean(self.coverage(text, "--strict", "core/*"))

    def test_go_path_with_spaces_and_colons(self):
        self.write("core dir/a.go")
        text = "mode: set\nexample.com/x:y/core dir/a.go:3.20,3.30 1 0\n"
        self.assert_gap(self.coverage(text, "--strict", "core dir/*"), "core dir/a.go: lines not covered: 3\n")

    def test_long_lists_are_cut_after_twelve(self):
        self.write("a.ts")
        for count, ending in ((12, "23"), (13, "23, and 1 more"), (14, "23, and 2 more")):
            with self.subTest(count):
                odd = range(1, 2 * count, 2)
                rows = "".join(f"DA:{n},0\nBRDA:{n},0,0,0\nBRDA:{n},0,1,1\n" for n in odd)
                code = self.coverage(f"SF:a.ts\n{rows}end_of_record\n", "--strict", "a.ts")
                branches = ending.replace("23", "23 (1/2)")
                self.assert_gap(code, f"21, {ending}\n", f"21 (1/2), {branches}\n")

    def test_same_line_in_two_classes_keeps_the_worst_branches(self):
        self.write("src/core/a.cs")
        line = '<lines><line number="3" hits="1" condition-coverage="{}"/></lines>'
        first, second = (line.format(c) for c in ("75% (3/4)", "50% (1/2)"))
        for order in ((first, second), (second, first)):
            body = f'{order[0]}</class><class name="B" filename="src/core/a.cs" line-rate="1">{order[1]}'
            with self.subTest(order[0]):
                self.assert_gap(self.coverage(cobertura(body), "--strict", "src/core/*"), "at lines: 3 (1/2)\n")

    def test_cobertura_branch_rate_zero_means_no_branches(self):
        self.write("src/core/a.cs")
        self.write("src/b.cs")
        body = (
            '<lines><line number="3" hits="1"/></lines></class><class name="B" filename="src/b.cs">'
            '<lines><line number="1" hits="1" condition-coverage="100% (2/2)"/></lines>'
        )
        text = cobertura(body, rates='line-rate="1" branch-rate="0"')
        self.assert_clean(self.coverage(text, "--strict", "src/core/*"))

    def test_cobertura_worst_rate_of_two_classes_is_shown(self):
        self.write("src/core/a.cs")
        other = '</class><class name="B" filename="src/core/a.cs" line-rate="0.9" branch-rate="0.4">'
        line = '<lines><line number="3" hits="1"/></lines>'
        text = cobertura(line + other + line, rates='line-rate="0.8" branch-rate="0.6"')
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "line coverage 80.0%", "branch coverage 40.0%")

    def test_clover_full_branch_total_passes(self):
        self.write("src/Bank.php")
        text = (
            '<coverage><project><file name="/ci/src/Bank.php"><line num="8" type="stmt" count="1"/>'
            '<metrics statements="1" coveredstatements="1" conditionals="7" coveredconditionals="7"/>'
            "</file></project></coverage>"
        )
        self.assert_clean(self.coverage(text, "--strict", "src/*"))

    def test_openclover_true_false_counts_are_not_read_as_arms(self):
        """OpenClover counts evaluations: true 5 times and never false is one branch of two."""
        self.write("src/A.java")
        text = (
            '<coverage><project><file name="A.java" path="/ci/src/A.java">'
            '<metrics statements="1" coveredstatements="1" conditionals="2" coveredconditionals="{}"/>'
            '<line num="4" count="5" type="cond" truecount="{}" falsecount="{}"/></file></project></coverage>'
        )
        self.assert_gap(self.coverage(text.format(1, 5, 0), "--strict", "src/*"), "branch coverage 50.0%")
        self.assert_gap(self.coverage(text.format(1, 1, 0), "--strict", "src/*"), "branch coverage 50.0%")
        self.assert_clean(self.coverage(text.format(2, 5, 3), "--strict", "src/*"))


class Jvm(Project):
    GAP = '<line nr="4" mi="3" ci="0" mb="0" cb="0"/><line nr="5" mi="1" ci="2" mb="1" cb="1"/>'
    FULL = '<line nr="4" mi="0" ci="1" mb="0" cb="2"/>'

    def test_jacoco(self):
        self.write("src/main/java/com/acme/core/Fee.java", "package com.acme.core;\n")
        text = f"<report>{jacoco('Fee.java', self.GAP)}</report>"
        self.assert_gap(self.coverage(text, "--strict", "src/main/java/*/core/*"), "covered: 4\n", "5 (1/2)")

    def test_kotlin_folders_without_the_root_package(self):
        self.write("src/main/kotlin/core/Fee.kt", KOTLIN)
        self.write("src/main/kotlin/other/Fee.kt", "package com.acme.other\n")
        text = f"<report>{jacoco('Fee.kt', self.GAP)}</report>"
        self.assert_gap(self.coverage(text, "--strict", "src/main/kotlin/core/*"), "core/Fee.kt: lines not covered: 4")

    def test_same_class_in_two_modules_uses_the_module_of_the_report(self):
        for module in ("one", "two"):
            self.write(f"{module}/src/com/acme/core/Fee.java", "package com.acme.core;\n")
        self.write("one/target/jacoco.xml", f"<report>{jacoco('Fee.java', self.FULL)}</report>")
        self.write("two/target/jacoco.xml", f"<report>{jacoco('Fee.java', self.GAP)}</report>")
        both = ("--coverage", "one/target/jacoco.xml", "--coverage", "two/target/jacoco.xml")
        self.assert_clean(self.run_script(*both, "--strict", "one/src/*"))
        self.assert_gap(self.run_script(*both, "--strict", "two/src/*"), "two/src/com/acme/core/Fee.java: lines")

    def test_aggregated_report_with_the_same_class_twice_is_refused(self):
        for module in ("one", "two"):
            self.write(f"{module}/src/com/acme/core/Fee.java", "package com.acme.core;\n")
        text = f"<report>{jacoco('Fee.java', self.FULL)}{jacoco('Fee.java', self.FULL)}</report>"
        code = self.coverage(text, "--strict", "one/src/*")
        both = "one/src/com/acme/core/Fee.java, two/src/com/acme/core/Fee.java"
        self.assert_gap(code, f"com/acme/core/Fee.java could be any of {both}.", "1 problem(s)")

    def test_pit(self):
        self.write("src/main/kotlin/core/Fee.kt", KOTLIN)
        rows = "".join(
            f"<mutation status='{status}'><sourceFile>Fee.kt</sourceFile><mutatedClass>com.acme.core.Fee$Inner</mutatedClass>"
            f"<lineNumber>{line}</lineNumber><mutator>org.pitest.x.MathMutator</mutator></mutation>"
            for line, status in enumerate(("KILLED", "SURVIVED", "NO_COVERAGE", "TIMED_OUT", "NON_VIABLE"), 1)
        )
        code = self.mutation(f"<mutations>{rows}</mutations>", "--strict", "src/main/kotlin/core/*")
        self.assert_gap(
            code, "Fee.kt:2: mutant survived: MathMutator", "Fee.kt:3: mutant in code no test", "2 problem(s)"
        )
        self.assertNotIn("could be any of", self.output)
        self.assertIn(
            "4 mutants tested in 1 strict files\nnote: mutants the tool leaves out of its score: {'non_viable': 1}",
            self.output,
        )


class MissingFiles(Project):
    def setUp(self):
        super().setUp()
        self.write("src/core/a.ts")
        self.full = LCOV_FULL.format("src/core/a.ts")

    def test_file_no_test_loads_fails(self):
        self.write("src/core/Badge.tsx")
        self.assert_gap(self.coverage(self.full, "--strict", "src/core/*"), "src/core/Badge.tsx: not in the coverage")

    def test_exclude_leaves_a_file_out(self):
        self.write("src/core/types.ts")
        self.assert_clean(self.coverage(self.full, "--strict", "src/core/*", "--exclude", "*/types.ts"))

    def test_tests_empty_files_and_declarations_are_not_expected(self):
        self.write("src/core/a.test.ts")
        self.write("src/core/globals.d.ts")
        self.write("src/core/empty.ts", "\n")
        self.assert_clean(self.coverage(self.full, "--strict", "src/core/*"))

    def test_a_second_language_without_a_report_fails(self):
        self.write("src/core/b.py")
        self.assert_gap(
            self.coverage(self.full, "--strict", "src/core/*"), "src/core/b.py: not in the coverage", "1 problem(s)"
        )
        self.assert_clean(self.coverage(self.full, "--strict", "src/core/*", "--exclude", "*.py"))

    def test_files_no_tool_measures_are_noted(self):
        self.write("src/core/a.css")
        self.assert_clean(self.coverage(self.full, "--strict", "src/core/*"))
        self.assertIn("no coverage tool measures these: src/core/a.css", self.output)

    def test_report_of_another_project_with_the_same_relative_name(self):
        self.write("web/src/core/a.ts")
        code = self.coverage(self.full, "--strict", "src/core/*", name="web/out/lcov.info")
        self.assert_gap(code, "src/core/a.ts: not in the coverage report")

    def test_same_name_elsewhere_prefers_the_exact_path(self):
        self.write("web/src/core/a.ts")
        self.assert_clean(self.coverage(self.full, "--strict", "src/core/*"))


class Globs(Project):
    def test_glob_without_a_match_is_an_error(self):
        self.write("src/core/a.ts")
        code = self.coverage(LCOV_FULL.format("src/core/a.ts"), "--strict", "src/cor/*")
        self.assert_unusable(code, "'src/cor/*' matches no source file")

    def test_double_star_matches_the_folder_itself(self):
        self.write("src/core/a.ts")
        code = self.coverage(LCOV_GAPS.format("src/core/a.ts"), "--strict", "./src/core/**/*.ts")
        self.assert_gap(code, "src/core/a.ts")


class Mutants(Project):
    def test_stryker_relative_to_its_project(self):
        self.write("web/src/a.ts")
        self.write("src/a.ts")
        rows = [
            {"status": status, "mutatorName": "Bool", "replacement": "true", "location": {"start": {"line": 9}}}
            for status in ("Killed", "Survived", "Survived", "NoCoverage", "CompileError", "Timeout")
        ]
        report = {"projectRoot": str(self.root / "web"), "files": {"src/a.ts": {"mutants": rows}}}
        self.assert_gap(
            self.mutation(report, "--strict", "web/src/*"), "web/src/a.ts:9: mutant survived: Bool -> true", "3 pro"
        )
        self.assert_clean(self.mutation(report, "--strict", "src/*"))

    def test_gremlins(self):
        self.write("core/a.go")
        rows = [
            {"type": "MATH", "status": s, "line": 3}
            for s in ("KILLED", "LIVED", "NOT COVERED", "NOT VIABLE", "TIMED OUT")
        ]
        report = {"go_module": "example.com/app", "files": [{"file_name": "core/a.go", "mutations": rows}]}
        self.assert_gap(self.mutation(report, "--strict", "core/*"), "a.go:3: mutant survived: MATH", "2 problem(s)")

    def test_cargo_mutants(self):
        self.write("src/core/a.rs")
        summaries = ("CaughtMutant", "MissedMutant", "Timeout", "Unviable")
        rows = [
            {
                "scenario": {"Mutant": {"file": "src/core/a.rs", "name": "replace f", "span": {"start": {"line": 5}}}},
                "summary": s,
            }
            for s in summaries
        ]
        report = {"outcomes": [{"scenario": "Baseline", "summary": "Success"}, *rows], "caught": 1, "missed": 1}
        self.assert_gap(
            self.mutation(report, "--strict", "src/core/*"), "a.rs:5: mutant survived: replace f", "1 problem(s)"
        )

    def test_mutmut_modules_packages_and_methods(self):
        self.write("src/pkg/core/__init__.py")
        self.write("src/pkg/core/a.py")
        self.write("src/pkg/other.py")
        text = (
            "    pkg.core.x_rate__mutmut_1: survived\n    pkg.core.a.xǁFeeǁtotal__mutmut_2: no tests\n"
            "    pkg.core.a.x_f__mutmut_3: timeout\n    pkg.other.x_g__mutmut_1: survived\n"
        )
        code = self.mutation(text, "--strict", "src/pkg/core/*")
        self.assert_gap(
            code, "core/__init__.py: mutant survived", "core/a.py: mutant in code no test runs", "2 problem(s)"
        )

    def test_old_option_name_and_empty_results_still_work(self):
        self.write("a.py")
        self.assert_clean(self.run_script("--mutmut-results", self.write("out/m.txt", ""), "--strict", "a.py"))


class UnusableReports(Project):
    def setUp(self):
        super().setUp()
        self.write("a.py")

    def test_unusable_mutation_reports(self):
        cases = {
            "totals only": ({"killed": 3, "survived": 0}, "totals only"),
            "other JSON": ({"x": 1}, "unrecognised mutation report"),
            "other text": ("error: no such command\n", "not a mutation report"),
            "other XML": ("<coverage/>", "not a PIT report"),
            "paths from elsewhere": ("zzz.x_f__mutmut_1: survived\n", "none of its files are in this folder"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name):
                self.assert_unusable(self.mutation(text, "--strict", "a.py"), message)

    def test_unusable_coverage_reports(self):
        cases = {
            "empty": ("", "no source files found"),
            "Istanbul's own JSON": ({"/x/a.py": {"statementMap": {}}}, "add the lcov reporter"),
            "broken XML": ("<coverage>", "ParseError"),
            "paths from elsewhere": (LCOV_FULL.format("zzz.py"), "none of its files are in this folder"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name):
                self.assert_unusable(self.coverage(text, "--strict", "a.py"), message)

    def test_same_file_name_in_an_unrelated_folder_is_not_a_match(self):
        self.write("src/core/a.py")
        self.write("b.py")
        text = LCOV_FULL.format("b.py") + LCOV_FULL.format("lib/other/a.py")
        self.assert_gap(self.coverage(text, "--strict", "src/core/*"), "src/core/a.py: not in the coverage report")

    def test_no_report_given(self):
        self.assert_unusable(self.run_script("--strict", "a.py"), "at least one of --coverage / --mutation")

    def test_report_covering_no_strict_file(self):
        self.write("b.ts")
        self.assert_gap(self.coverage(LCOV_FULL.format("b.ts"), "--strict", "a.py"), "a.py: not in the coverage report")

    def test_missing_report(self):
        self.assert_unusable(self.run_script("--coverage", "nope.xml", "--strict", "a.py"), "FileNotFoundError")

    def test_mutation_score_rejects_other_xml(self):
        self.write("out/x.xml", "<coverage/>")
        self.assertEqual(self.run_script("out/x.xml", script="mutation_score.py"), 2)


if __name__ == "__main__":
    unittest.main()
