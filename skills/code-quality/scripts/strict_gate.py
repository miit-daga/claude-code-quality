#!/usr/bin/env python3
"""Strict profile for part of a project, in any language: 100% line and branch coverage and zero
surviving mutants for the files matched by --strict (for example payments, auth or redaction
code), while the rest of the project stays on the Standard gates.

Usage, from the repo root:
  python strict_gate.py --coverage coverage.json --strict 'src/pkg/core/*' [--strict ...]
  python strict_gate.py --coverage web/coverage/lcov.info --mutation web/reports/mutation/mutation.json \\
      --strict 'web/src/domain/*'

Coverage reports (detected from the content): coverage.py JSON, lcov, Cobertura, JaCoCo/Kover,
Clover, Go cover profile. Mutation reports: Stryker JSON, PIT mutations.xml, gremlins JSON,
cargo-mutants outcomes.json, and the text printed by `mutmut results`.

Both options repeat (one report per module or language). Each report has to show full coverage on
its own for the strict files it lists, so merge the reports of separate test suites first.

A glob's * also matches subfolders. These fail too, because they would otherwise hide a gap:
  * a --strict glob that matches no file
  * a strict file missing from the coverage report (no test loads it). Tests and empty files are
    skipped; use --exclude for files with nothing to run, such as type declarations
  * a report without branch data. Go has no branch coverage and is accepted; for other tools
    without it (stable Rust, PCOV) pass --lines-only

Exit code 0 when clean, 1 on a gap, 2 when a report or glob can't be used.
Needs _files.py, coverage_detail.py, mutation_score.py and report_paths.py beside it.
"""

from __future__ import annotations

import argparse
import fnmatch
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _files import list_files
from coverage_detail import FileDetail, load_detail
from mutation_score import KILLED, NO_COVERAGE, SURVIVED, Mutant, load_mutants
from report_paths import SourceIndex

# A report measures whole language families: a .tsx file no test loads is missing from a report
# that lists only .ts files.
FAMILIES = (
    {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"},
    {".java", ".kt", ".scala", ".groovy"},
    {".cs", ".fs", ".vb"},
    {".c", ".cc", ".cpp", ".cxx"},
)
TEST_FILES = (
    "test_*", "*_test.*", "*_spec.*", "*.test.*", "*.spec.*", "conftest.py",
    "*Test.java", "*Tests.java", "*Test.kt", "*Tests.kt", "*Tests.cs", "*Test.cs", "*Test.php",
)  # fmt: skip
MAX_RANGES = 12


def matches(path: Path, glob: str) -> bool:
    """fnmatch, where `**/` also matches no folder at all, as in most other tools."""
    name = path.as_posix()
    glob = glob.removeprefix("./")
    return fnmatch.fnmatch(name, glob) or fnmatch.fnmatch(name, glob.replace("**/", ""))


def family(path: Path) -> frozenset[str]:
    return next((frozenset(f) for f in FAMILIES if path.suffix in f), frozenset({path.suffix}))


def is_testable(path: Path) -> bool:
    if path.name.endswith(".d.ts") or any(fnmatch.fnmatch(path.name, t) for t in TEST_FILES):
        return False
    return bool(path.read_bytes().strip())


def ranges(lines: set[int]) -> str:
    """{4, 5, 6, 9} -> '4-6, 9'"""
    spans: list[list[int]] = []
    for line in sorted(lines):
        if spans and line == spans[-1][1] + 1:
            spans[-1][1] = line
        else:
            spans.append([line, line])
    shown = [f"{a}-{b}" if b > a else str(a) for a, b in spans[:MAX_RANGES]]
    more = [f"and {len(spans) - MAX_RANGES} more"] if len(spans) > MAX_RANGES else []
    return ", ".join(shown + more)


def coverage_gaps(detail: FileDetail) -> list[str]:
    gaps = []
    if detail.missed:
        gaps.append(f"lines not covered: {ranges(detail.missed)}")
    elif detail.line_rate < 1:
        gaps.append(f"line coverage {detail.line_rate:.1%} (this report does not say on which lines)")
    partial = detail.partial_branches()
    if not partial and detail.branch_rate is not None and detail.branch_rate < 1:
        gaps.append(f"branch coverage {detail.branch_rate:.1%} (this report does not say on which lines)")
    if partial:
        shown = [f"{n} ({c}/{t})" for n, (c, t) in list(partial.items())[:MAX_RANGES]]
        more = [f"and {len(partial) - MAX_RANGES} more"] if len(partial) > MAX_RANGES else []
        gaps.append(f"branches not covered at lines: {', '.join(shown + more)}")
    return gaps


class StrictGate:
    def __init__(self, globs: list[str], exclude: list[str]) -> None:
        files = list_files(["."])
        for glob in globs:
            if not any(matches(f, glob) for f in files):
                raise ValueError(f"--strict {glob!r} matches no source file here (a folder needs /* at the end)")
        self.index = SourceIndex(files)
        self.strict = {
            f for f in files if any(matches(f, g) for g in globs) and not any(matches(f, g) for g in exclude)
        }
        self.problems: list[str] = []
        self.notes: list[str] = []

    def _located(self, aliases: list[str], report: Path) -> list[Path]:
        found = self.index.resolve(aliases, report)
        if len(found) > 1 and self.strict.intersection(found):
            self.notes.append(f"{report}: {aliases[-1]} could be any of {', '.join(map(str, found))}; checked as all")
        return found

    def check_coverage(self, reports: list[Path], lines_only: bool) -> None:
        listed: set[Path] = set()
        for path in reports:
            report = load_detail(path)
            if not report.branches_measured and not lines_only:
                self.problems.append(
                    f"{path}: no branch data in this {report.kind} report. Turn on branch coverage, "
                    "or pass --lines-only if the tool has none"
                )
            in_report: set[Path] = set()
            for detail in report.files:
                files = self._located(detail.aliases, path)
                in_report.update(files)
                gaps = coverage_gaps(detail)
                self.problems += [f"{f}: {gap}" for f in files if f in self.strict for gap in gaps]
            if not in_report:
                raise ValueError(
                    f"{path}: none of its files are in this folder (for example {report.files[0].aliases[-1]})"
                )
            listed |= in_report
        self._check_missing(listed)

    def _check_missing(self, listed: set[Path]) -> None:
        measured = frozenset().union(*(family(f) for f in listed))
        expected = {f for f in self.strict if f.suffix in measured and is_testable(f)}
        for file in sorted(expected - listed):
            self.problems.append(
                f"{file}: not in the coverage report. No test loads it, or it has nothing to measure (then --exclude it)"
            )
        checked = self.strict & (listed | expected)
        if not checked:
            raise ValueError("the coverage reports cover none of the --strict files")
        other = sorted({f.suffix for f in self.strict if f.suffix not in measured})
        if other:
            self.notes.append(f"strict files not measured by these coverage reports: {', '.join(other)}")
        self.notes.append(f"coverage: {len(checked)} strict files checked")

    def _judge(self, file: Path, status: str, mutant: Mutant) -> None:
        where = f"{file}:{mutant.line}" if mutant.line else str(file)
        if status in SURVIVED:
            self.problems.append(f"{where}: mutant survived: {mutant.what}")
        elif status in NO_COVERAGE:
            self.problems.append(f"{where}: mutant in code no test runs: {mutant.what}")

    def check_mutants(self, reports: list[Path]) -> None:
        checked: Counter[str] = Counter()
        for path in reports:
            mutants = load_mutants(path)
            known = False
            for mutant in mutants:
                files = self._located(list(mutant.aliases), path)
                known = known or bool(files)
                for file in self.strict.intersection(files):
                    status = mutant.status.strip().lower()
                    checked[status] += 1
                    self._judge(file, status, mutant)
            if mutants and not known:
                raise ValueError(f"{path}: none of its files are in this folder (for example {mutants[0].aliases[-1]})")
        unscored = {s: n for s, n in checked.items() if s not in KILLED | SURVIVED | NO_COVERAGE}
        detail = f", not scored: {unscored}" if unscored else ""
        self.notes.append(f"mutation: {sum(checked.values())} mutants listed in strict files{detail}")


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coverage", type=Path, action="append", default=[], metavar="REPORT")
    ap.add_argument("--mutation", "--mutmut-results", type=Path, action="append", default=[], metavar="REPORT")
    ap.add_argument("--strict", action="append", default=[], metavar="GLOB", help="strict files (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="files to leave out (repeatable)")
    ap.add_argument("--lines-only", action="store_true", help="accept coverage reports without branch data")
    args = ap.parse_args()
    if not args.strict or not (args.coverage or args.mutation):
        ap.error("give --strict and at least one of --coverage / --mutation")
    return args


def main() -> int:
    args = parse_args()
    try:
        gate = StrictGate(args.strict, args.exclude)
        if args.coverage:
            gate.check_coverage(args.coverage, args.lines_only)
        if args.mutation:
            gate.check_mutants(args.mutation)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as err:
        print(f"strict_gate: cannot check: {type(err).__name__}: {err}", file=sys.stderr)
        return 2
    for note in dict.fromkeys(gate.notes):
        print(f"note: {note}")
    problems = gate.problems
    for problem in problems:
        print(f"STRICT  {problem}")
    print(f"strict gate: {len(problems)} problem(s)" if problems else "strict gate: OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
