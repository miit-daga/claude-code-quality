"""strict_gate.py must never say OK because it judged the wrong file, or did not look at all."""

import shutil
import subprocess
import sys
import unittest

from support import LCOV_FULL, LCOV_GAPS, SCRIPTS, Project


def stryker(**files):
    rows = {name: {"mutants": [{"status": s} for s in statuses]} for name, statuses in files.items()}
    return {"files": rows}


class ReportNames(Project):
    def test_name_is_read_from_the_folder_of_the_report(self):
        """Vitest leaves files no test loads out of the report; SF:utils.ts is web/utils.ts."""
        self.write("web/utils.ts")
        self.write("web/src/domain/utils.ts")
        code = self.coverage(LCOV_FULL.format("utils.ts"), "--strict", "web/src/domain/*", name="web/out/lcov.info")
        self.assert_gap(code, "web/src/domain/utils.ts: not in the coverage report", "1 problem(s)")
        self.assertNotIn("could be any of", self.output)

    def test_name_that_fits_two_projects_is_refused(self):
        for project in ("web", "admin"):
            self.write(f"{project}/src/full.ts")
        code = self.coverage(LCOV_FULL.format("src/full.ts"), "--strict", "admin/src/*")
        self.assert_gap(code, "src/full.ts could be any of admin/src/full.ts, web/src/full.ts.", "1 problem(s)")

    def test_ambiguous_name_does_not_matter_outside_the_strict_files(self):
        for name in ("web/src/full.ts", "admin/src/full.ts", "core/a.ts"):
            self.write(name)
        text = LCOV_FULL.format("src/full.ts") + LCOV_FULL.format("core/a.ts")
        self.assert_clean(self.coverage(text, "--strict", "core/*"))

    def test_entry_for_an_ignored_file_is_not_given_to_another(self):
        self.write("web/out/utils.ts")
        self.write("web/src/utils.ts")
        self.write("web/src/a.ts")
        text = LCOV_FULL.format("out/utils.ts").replace("out/utils.ts", "utils.ts") + LCOV_FULL.format("src/a.ts")
        code = self.coverage(text, "--strict", "web/src/*", name="web/out/lcov.info")
        self.assert_gap(code, "web/src/utils.ts: not in the coverage report", "1 problem(s)")

    def test_absolute_source_folder_wins_over_the_same_name_at_the_root(self):
        self.write("src/a.cs")
        self.write("web/src/a.cs")
        text = (
            f"<coverage><source>{self.root / 'web'}</source><class filename='src/a.cs' line-rate='1'>"
            "<lines><line number='1' hits='1' condition-coverage='100% (2/2)'/></lines></class></coverage>"
        )
        self.assert_clean(self.coverage(text, "--strict", "web/src/*", name="report.xml"))
        self.assert_gap(self.coverage(text, "--strict", "src/*", name="report.xml"), "src/a.cs: not in the coverage")

    def test_go_module_in_a_subfolder(self):
        self.write("backend/go.mod", "module example.com/app\n\ngo 1.24\n")
        self.write("backend/core/a.go")
        self.write("backend/main.go")
        self.write("main.go")
        text = (
            "mode: set\nexample.com/app/core/a.go:3.20,5.2 2 1\nexample.com/app/main.go:3.1,4.2 1 0\n"
            "example.com/app/gone/core/a.go:3.1,4.2 1 0\n"
        )
        self.assert_clean(self.coverage(text, "--strict", "backend/core/*"))
        self.assert_gap(self.coverage(text, "--strict", "backend/main.go"), "backend/main.go: lines not covered: 3-4\n")

    def test_nested_go_module_belongs_to_the_inner_one(self):
        self.write("app/go.mod", "module example.com/app\n")
        self.write("app/tools/a.go")
        self.write("toolbox/go.mod", "module example.com/app/tools\n")
        self.write("toolbox/a.go")
        text = "mode: set\nexample.com/app/tools/a.go:3.1,4.2 1 1\n"
        self.assert_clean(self.coverage(text, "--strict", "toolbox/*"))
        self.assertIn("coverage: 1 strict files checked", self.output)
        self.assert_gap(self.coverage(text, "--strict", "app/*"), "app/tools/a.go: not in the coverage report")

    def test_copies_of_a_go_module_are_told_apart_by_the_report(self):
        for copy in ("v1", "v2"):
            self.write(f"{copy}/go.mod", "module example.com/app\n")
            self.write(f"{copy}/core/a.go")
        text = "mode: set\nexample.com/app/core/a.go:3.1,4.2 1 1\n"
        code = self.coverage(text, "--strict", "v1/core/*", name="v2/out/cover.out")
        self.assert_gap(code, "v1/core/a.go: not in the coverage report", "1 problem(s)")
        self.assert_clean(self.coverage(text, "--strict", "v2/core/*", name="v2/out/cover.out"))
        code = self.coverage(text, "--strict", "v1/core/*", name="out/cover.out")
        self.assert_gap(code, "core/a.go could be any of v1/core/a.go, v2/core/a.go.")

    def test_other_prefix_explains_what_to_do(self):
        self.write("backend/src/pkg/a.py")
        code = self.coverage(LCOV_FULL.format("/app/src/pkg/a.py"), "--strict", "backend/src/*")
        self.assert_unusable(code, "Run this from the folder the tests ran in")


class MissingMutants(Project):
    def setUp(self):
        super().setUp()
        self.write("src/pay/a.ts")
        self.write("src/other/b.ts")

    def test_mutants_in_files_that_cannot_be_found_fail(self):
        report = stryker(**{"/ci/app/pay/a.ts": ["Survived", "Killed", "Ignored"], "src/other/b.ts": ["Killed"]})
        code = self.mutation(report, "--strict", "src/pay/*")
        self.assert_gap(
            code,
            "2 mutants may be in a strict file, but their path is not in this folder (for example /ci/app/pay/a.ts)",
        )

    def test_mutants_in_an_unknown_file_far_from_the_strict_ones_are_noted(self):
        """PIT also mutates classes that an annotation processor wrote into target/."""
        report = stryker(**{"src/pay/a.ts": ["Killed"], "gen/OrderMapperImpl.ts": ["Survived", "Killed"]})
        self.assert_clean(self.mutation(report, "--strict", "src/pay/*"))
        self.assertIn("2 mutants are in files not found here, none named like a strict file", self.output)
        self.assertIn("(for example gen/OrderMapperImpl.ts)", self.output)

    def test_unknown_python_package_is_compared_by_its_folder(self):
        self.write("src/pkg/pay/__init__.py")
        text = "pkg.pay.x_f__mutmut_1: killed\n{}.x_g__mutmut_1: survived\n"
        self.assert_clean(self.mutation(text.format("pkg.gone"), "--strict", "src/pkg/pay/*"))
        self.assert_gap(
            self.mutation(text.format("old.pay"), "--strict", "src/pkg/pay/*"), "1 mutants may be in a strict file"
        )

    def test_mutants_never_run_fail_and_invalid_ones_are_noted(self):
        report = stryker(
            **{"src/pay/a.ts": ["Killed", "Pending", "Pending", "RuntimeError", "CompileError", "Ignored"]}
        )
        code = self.mutation(report, "--strict", "src/pay/*")
        self.assert_gap(code, "src/pay/a.ts: mutants without a result: 2 pending\n", "1 problem(s)")
        self.assertIn("{'runtimeerror': 1, 'compileerror': 1, 'ignored': 1}", self.output)

    def test_strict_file_without_mutants_is_noted_and_can_be_required(self):
        report = stryker(**{"src/other/b.ts": ["Killed"]})
        self.assert_clean(self.mutation(report, "--strict", "src/pay/*"))
        self.assertIn(
            "strict files without a tested mutant (--require-mutants fails on these): src/pay/a.ts", self.output
        )
        code = self.mutation(report, "--strict", "src/pay/*", "--require-mutants")
        self.assert_gap(code, "src/pay/a.ts: no mutants were tested in it")
        self.assert_clean(self.mutation(report, "--strict", "src/other/*", "--require-mutants"))

    def test_mutmut_file_left_out_of_a_partial_run(self):
        self.write("src/pkg/a.py")
        self.write("src/pkg/b.py")
        text = "pkg.a.x_f__mutmut_1: killed\npkg.b.x_g__mutmut_1: not checked\n"
        self.assert_clean(self.mutation(text, "--strict", "src/pkg/*"))
        self.assertIn("fails on these): src/pkg/b.py", self.output)
        code = self.mutation(text + "pkg.a.x_f__mutmut_2: not checked\n", "--strict", "src/pkg/*")
        self.assert_gap(code, "src/pkg/a.py: mutants without a result: 1 not checked\n", "1 problem(s)")

    def test_mutmut_suspicious_is_not_a_pass(self):
        self.write("src/pkg/a.py")
        code = self.mutation("pkg.a.x_f__mutmut_1: suspicious\n", "--strict", "src/pkg/*")
        self.assert_gap(code, "src/pkg/a.py: mutants without a result: 1 suspicious")

    def test_mutmut_name_is_a_full_path(self):
        self.write("src/utils.py")
        self.write("src/pkg/pay/utils.py")
        text = "utils.x_top__mutmut_2: survived\npkg.pay.utils.x_f__mutmut_1: killed\n"
        self.assert_clean(self.mutation(text, "--strict", "src/pkg/pay/*"))
        self.assert_gap(self.mutation(text, "--strict", "src/utils.py"), "src/utils.py: mutant survived: utils.x_top")

    def test_mutmut_module_that_does_not_exist(self):
        self.write("src/pkg/pay/utils.py")
        text = "utils.x_top__mutmut_2: survived\npkg.pay.utils.x_f__mutmut_1: killed\n"
        code = self.mutation(text, "--strict", "src/pkg/pay/*")
        self.assert_gap(
            code,
            "1 mutants may be in a strict file, but their path is not in this folder (for example utils.x_top__mutmut_2)",
        )


class NothingToRun(Project):
    def setUp(self):
        super().setUp()
        self.write("src/a.ts")

    A = (
        "<class filename='src/a.ts' line-rate='1'>"
        "<lines><line number='1' hits='1' condition-coverage='100% (2/2)'/></lines></class>"
    )

    def types_file(self, rate, methods=""):
        self.write("src/types.ts")
        types = f"<class filename='src/types.ts' line-rate='{rate}' branch-rate='0'>{methods}<lines></lines></class>"
        return self.coverage(f"<coverage>{types}{self.A}</coverage>", "--strict", "src/*")

    def test_cobertura_types_only_file(self):
        """Vitest 4 writes no lines at all, Vitest 3 a made-up method that counts as hit."""
        method = '<methods><method name="(empty-report)" hits="1"><lines><line number="1" hits="1"/></lines></method></methods>'
        self.assert_clean(self.types_file(0))
        self.assert_clean(self.types_file(0, method))

    def test_cobertura_rate_still_counts_without_lines(self):
        self.assert_gap(self.types_file(0.5), "src/types.ts: line coverage 50.0%")

    def test_cobertura_lines_listed_only_under_methods(self):
        method = '<methods><method><lines><line number="7" hits="0"/></lines></method></methods>'
        self.assert_gap(self.types_file(0, method), "src/types.ts: lines not covered: 7")

    def test_a_run_that_checked_nothing_is_not_ok(self):
        self.write("src/b.test.ts")
        self.write("src/c.css")
        report = LCOV_FULL.format("src/a.ts")
        code = self.coverage(report, "--strict", "src/b.test.ts", "--strict", "src/c.css")
        self.assert_unusable(code, "no strict file was checked")

    def test_rust_module_lists_and_java_package_info(self):
        self.write(
            "src/mod.rs",
            "//! Payments; see README\n#![allow(unused)]\npub mod fee;\npub(crate) mod tax;\npub use fee::{a, b};\n",
        )
        self.write("src/package-info.java", "package com.acme;\n")
        self.assert_clean(self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/*"))

    def test_rust_module_with_code_is_expected(self):
        self.write("src/mod.rs", "pub mod fee;\nuse fee::a;\npub fn total() -> i32 { use fee::b; a() }\n")
        code = self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/*")
        self.assert_gap(code, "src/mod.rs: not in the coverage report")

    def test_files_named_like_tests_are_listed(self):
        self.write("src/openapi_spec.py")
        self.assert_clean(self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/*"))
        self.assertIn("because they are named like tests: src/openapi_spec.py", self.output)

    def test_lcov_with_totals_only(self):
        text = "SF:src/a.ts\nLF:10\nLH:5\nBRDA:1,0,0,1\nend_of_record\n"
        self.assert_gap(self.coverage(text, "--strict", "src/*"), "src/a.ts: line coverage 50.0%")
        self.assert_clean(self.coverage(text.replace("LH:5", "LH:10"), "--strict", "src/*"))


class Options(Project):
    def test_folder_names_and_brackets(self):
        self.write("app/[id]/page.ts")
        report = LCOV_GAPS.format("app/[id]/page.ts")
        for glob in ("app", "app/", "app/[id]/*", "app/[id]/page.ts"):
            with self.subTest(glob):
                self.assert_gap(self.coverage(report, "--strict", glob), "app/[id]/page.ts: lines not covered")

    def test_exclude_that_matches_nothing_is_noted(self):
        self.write("src/a.ts")
        self.assert_clean(self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/*", "--exclude", "src/tpyes.ts"))
        self.assertIn("--exclude 'src/tpyes.ts' matches no strict file", self.output)

    def test_same_gap_listed_twice_counts_once(self):
        self.write("src/com/acme/Fee.java", "package com.acme;\n")
        source = (
            '<package name="com/acme"><sourcefile name="Fee.java"><line nr="4" mi="3" ci="0"/></sourcefile></package>'
        )
        code = self.coverage(f"<report>{source}{source}</report>", "--strict", "src/*")
        self.assert_gap(code, "Fee.java: lines not covered: 4", "1 problem(s)")

    def test_strict_file_in_a_build_folder_outside_git(self):
        shutil.rmtree(self.root / ".git")
        self.write("src/a.ts")
        self.write("src/reports/b.ts")
        self.write("src/node_modules/c.ts")
        code = self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/*", name="lcov.info")
        self.assert_unusable(code, "src/reports/b.ts is strict, but outside a git repo")
        self.assert_clean(self.coverage(LCOV_FULL.format("src/a.ts"), "--strict", "src/a.ts", name="lcov.info"))

    def test_missing_companion_file_is_not_reported_as_a_gap(self):
        self.write("src/a.ts")
        script = self.root / self.write("tools/strict_gate.py", (SCRIPTS / "strict_gate.py").read_text())
        done = subprocess.run([sys.executable, "-B", script, "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 2)
        self.assertIn("Copy _files.py, coverage_detail.py, mutation_score.py and report_paths.py", done.stderr)


class MutationScoreInput(Project):
    def test_byte_order_mark_and_empty_replacement(self):
        rows = '[{"status": "Killed", "mutatorName": "A", "replacement": null}]'
        self.write("out/m.json", '\ufeff{"files": {"a.ts": {"mutants": ' + rows + "}}}")
        self.assertEqual(self.run_script("out/m.json", script="mutation_score.py"), 0, self.output)
        self.assertIn("killed=1", self.output)


if __name__ == "__main__":
    unittest.main()
