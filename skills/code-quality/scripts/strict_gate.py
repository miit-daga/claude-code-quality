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
cargo-mutants outcomes.json, and the text printed by `mutmut results --all true`.

Both options repeat (one report per module or language). Each report has to show full coverage on
its own for the strict files it lists, so merge the reports of separate test suites first. Leave a
report where the tool wrote it: its folder tells which sub-project it belongs to.

A glob's * also matches subfolders. These fail too, because they would otherwise hide a gap:
  * a --strict glob that matches no file
  * a strict file missing from every coverage report, whatever its language. Tests, empty files,
    package-info.java and Rust files with only mod/use lines are not expected there; use --exclude
    for other files with nothing to run, such as interfaces and type declarations
  * a report without branch data. Go has no branch coverage and is accepted; for other tools
    without it (stable Rust, PCOV) pass --lines-only
  * a report name that fits several files, or mutants with a strict file's name in an unknown folder
  * mutants of a strict file that were never tested

A strict file with no mutants is only noted, because mutation often runs on changed files only.
On a full run, add --require-mutants to fail on it.

Exit code 0 when clean, 1 on a gap, 2 when a report or glob can't be used.
Needs _files.py, coverage_detail.py, mutation_score.py and report_paths.py beside it.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from functools import cache
from pathlib import Path, PurePath, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _files import ALWAYS_SKIP, SOURCE_EXTS, _git_files, list_files, read_text
    from coverage_detail import FileDetail, load_detail
    from mutation_score import KILLED, NO_COVERAGE, SURVIVED, Mutant, load_mutants
    from report_paths import SourceIndex
except ImportError as missing:
    print(
        f"strict_gate: {missing}. Copy _files.py, coverage_detail.py, mutation_score.py and "
        "report_paths.py from the same version next to it.",
        file=sys.stderr,
    )
    sys.exit(2)

# No coverage tool lists these, so their absence says nothing.
NOT_MEASURED = {".css", ".scss", ".sass", ".less", ".pyi", ".rbs", ".erb", ".kts", ".h", ".hpp"}
TEST_FILES = (
    "test_*", "*_test.*", "*_spec.*", "*.test.*", "*.spec.*", "conftest.py",
    "*Test.java", "*Tests.java", "*Test.kt", "*Tests.kt", "*Tests.cs", "*Test.cs", "*Test.php",
)  # fmt: skip
# Left out of the score by the tools themselves: the mutant was invalid, or switched off on purpose.
NOT_VALID = {
    "ignored", "skipped", "compileerror", "runtimeerror", "unviable", "non_viable", "not viable",
    "caught by type check", "equivalent",
}  # fmt: skip
NOT_RUN = "not checked"
MAX_SHOWN = 12


@cache
def spellings(glob: str) -> frozenset[str]:
    """`**/` also matches no folder at all, an existing folder stands for everything in it, and
    [ ] can be part of a name (Next.js routes such as app/[id]/page.tsx)."""
    glob = glob.removeprefix("./").rstrip("/")
    globs = {f"{glob}/*"} if Path(glob).is_dir() else {glob, glob.replace("**/", "")}
    return frozenset(globs | {g.replace("[", "[[]") for g in globs})


def matches(path: Path, glob: str) -> bool:
    return any(fnmatch.fnmatch(path.as_posix(), g) for g in spellings(glob))


def is_test(path: Path) -> bool:
    return any(fnmatch.fnmatch(path.name, t) for t in TEST_FILES)


def only_declares_modules(rust: str) -> bool:
    code = re.sub(r"//[^\n]*|/\*.*?\*/|#!?\[[^\]]*\]", "", rust, flags=re.DOTALL)
    item = re.compile(r"\s*(pub(\([^)]*\))?\s+)?(mod\s+\w+|use\s.*)\s*", re.DOTALL)
    return all(item.fullmatch(part) for part in code.split(";") if part.strip())


def has_code(path: Path) -> bool:
    if (
        path.suffix in NOT_MEASURED
        or path.name.endswith(".d.ts")
        or path.name in ("package-info.java", "module-info.java")
    ):
        return False
    text = read_text(path)
    return bool(text.strip()) and not (path.suffix == ".rs" and only_declares_modules(text))


def shown(items: list[str]) -> str:
    more = [f"and {len(items) - MAX_SHOWN} more"] if len(items) > MAX_SHOWN else []
    return ", ".join(items[:MAX_SHOWN] + more)


def ranges(lines: set[int]) -> str:
    """{4, 5, 6, 9} -> '4-6, 9'"""
    spans: list[list[int]] = []
    for line in sorted(lines):
        if spans and line == spans[-1][1] + 1:
            spans[-1][1] = line
        else:
            spans.append([line, line])
    return shown([f"{a}-{b}" if b > a else str(a) for a, b in spans])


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
        gaps.append(f"branches not covered at lines: {shown([f'{n} ({c}/{t})' for n, (c, t) in partial.items()])}")
    return gaps


def source_files(globs: list[str]) -> list[Path]:
    files = list_files(["."])
    for glob in globs:
        if not any(matches(f, glob) for f in files):
            raise ValueError(f"--strict {glob!r} matches no source file here")
    if _git_files(["."]) is None:
        # Outside git, _files.py leaves out folders such as reports/ and build/. That must not hide strict files.
        known = set(files)
        for path in Path().rglob("*"):
            source = path.suffix in SOURCE_EXTS and not ALWAYS_SKIP.intersection(path.parts)
            if source and path not in known and any(matches(path, g) for g in globs):
                raise ValueError(f"{path} is strict, but outside a git repo its folder is skipped as build output")
    return files


class StrictGate:
    def __init__(self, globs: list[str], exclude: list[str]) -> None:
        files = source_files(globs)
        self.index = SourceIndex(files)
        strict = {f for f in files if any(matches(f, g) for g in globs)}
        self.strict = {f for f in strict if not any(matches(f, g) for g in exclude)}
        self.expected = {f for f in self.strict if not is_test(f) and has_code(f)}
        self.ambiguous: set[Path] = set()
        self.problems: list[str] = []
        self.notes = [
            f"--exclude {g!r} matches no strict file" for g in exclude if not any(matches(f, g) for f in strict)
        ]

    def _located(self, aliases: tuple[str, ...], report: Path, exact: bool = False) -> list[Path] | None:
        """The file an entry is about, None when it can't be found. An ambiguous name is refused:
        it would judge a file by another's data."""
        found = self.index.resolve(aliases, report, exact)
        if found is None or len(found) < 2:
            return found
        if self.strict.intersection(found):
            self.ambiguous.update(found)
            self._problem(
                f"{report}: {aliases[-1]} could be any of {', '.join(sorted(map(str, found)))}. "
                "Keep the report in its own project folder, or run this from there"
            )
        return []

    def _problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def check_coverage(self, reports: list[Path], lines_only: bool) -> None:
        listed: set[Path] = set()
        for path in reports:
            report = load_detail(path)
            if not report.branches_measured and not lines_only:
                self._problem(
                    f"{path}: no branch data in this {report.kind} report. Turn on branch coverage, "
                    "or pass --lines-only if the tool has none"
                )
            in_report: set[Path] = set()
            for detail in report.files:
                files = self._located(tuple(detail.aliases), path) or []
                in_report.update(files)
                for file in self.strict.intersection(files):
                    for gap in coverage_gaps(detail):
                        self._problem(f"{file}: {gap}")
            if not in_report and not self.ambiguous:
                raise ValueError(not_here(path, report.files[0].aliases[-1]))
            listed |= in_report
        self._check_missing(listed)

    def _check_missing(self, listed: set[Path]) -> None:
        for file in sorted(self.expected - listed - self.ambiguous):
            self._problem(
                f"{file}: not in the coverage report. No test loads it, or it has nothing to measure (then --exclude it)"
            )
        absent = self.strict - listed - self.expected
        as_tests = sorted(str(f) for f in absent if is_test(f))
        if as_tests:
            self.notes.append(
                f"not expected in the coverage report, because they are named like tests: {shown(as_tests)}"
            )
        unmeasured = sorted(str(f) for f in absent if f.suffix in NOT_MEASURED)
        if unmeasured:
            self.notes.append(f"no coverage tool measures these: {shown(unmeasured)}")
        if not self.strict & listed and not self.problems:
            raise ValueError(
                "no strict file was checked: all are tests, excluded, or of a kind no coverage tool measures"
            )
        self.notes.append(f"coverage: {len(self.strict & listed)} strict files checked")

    def check_mutants(self, reports: list[Path], required: bool) -> None:
        by_file: dict[Path, Counter[str]] = {}
        for path in reports:
            mutants = load_mutants(path)
            lost = [m for m in mutants if not self._judge(m, path, by_file)]
            if mutants and len(lost) == len(mutants):
                raise ValueError(not_here(path, lost[0].label))
            self._report_lost(lost, path)
        self._check_statuses(by_file, required)

    def _report_lost(self, lost: list[Mutant], report: Path) -> None:
        """A mutant in a file that can't be found fails only when it could be in a strict one, which
        needs the same file name. Others are, for example, in classes an annotation processor wrote."""
        names = {name_of(f) for f in self.strict}
        close = [m for m in lost if names.intersection(name_of(PurePosixPath(a.replace("\\", "/"))) for a in m.aliases)]
        if close:
            self._problem(
                f"{report}: {len(close)} mutants may be in a strict file, but their path is not in this folder "
                f"(for example {close[0].label})"
            )
        far = [m for m in lost if m not in close]
        if far:
            self.notes.append(
                f"{report}: {len(far)} mutants are in files not found here, none named like a strict file "
                f"(for example {far[0].label})"
            )

    def _judge(self, mutant: Mutant, report: Path, by_file: dict[Path, Counter[str]]) -> bool:
        """Record one mutant. False when nobody can say which file it is in."""
        status = mutant.status.strip().lower()
        files = self._located(mutant.aliases, report, mutant.exact)
        for file in self.strict.intersection(files or []):
            by_file.setdefault(file, Counter())[status] += 1
            where = f"{file}:{mutant.line}" if mutant.line else str(file)
            if status in SURVIVED:
                self.problems.append(f"{where}: mutant survived: {mutant.what}")
            elif status in NO_COVERAGE:
                self.problems.append(f"{where}: mutant in code no test runs: {mutant.what}")
        return files is not None or status in NOT_VALID

    def _check_statuses(self, by_file: dict[Path, Counter[str]], required: bool) -> None:
        scored = KILLED | SURVIVED | NO_COVERAGE
        for file, statuses in sorted(by_file.items()):
            never = {s: n for s, n in statuses.items() if s not in scored | NOT_VALID}
            # mutmut lists every file as "not checked" when only the changed ones were run.
            if never and set(statuses) != {NOT_RUN}:
                self._problem(
                    f"{file}: mutants without a result: {', '.join(f'{n} {s}' for s, n in sorted(never.items()))}"
                )
        tested = {f for f, statuses in by_file.items() if scored.intersection(statuses)}
        untested = sorted(map(str, self.expected - tested - self.ambiguous))
        if untested and required:
            for file in untested:
                self._problem(f"{file}: no mutants were tested in it (nothing to mutate? then --exclude it)")
        elif untested:
            self.notes.append(
                f"strict files without a tested mutant (--require-mutants fails on these): {shown(untested)}"
            )
        total = Counter[str]()
        for statuses in by_file.values():
            total.update(statuses)
        self.notes.append(
            f"mutation: {sum(n for s, n in total.items() if s in scored)} mutants tested in {len(tested)} strict files"
        )
        invalid = {s: n for s, n in total.items() if s in NOT_VALID}
        if invalid:
            self.notes.append(f"mutants the tool leaves out of its score: {invalid}")


def name_of(path: PurePath) -> str:
    """The file name; every Python package has an __init__.py, so that one goes with its folder."""
    return "/".join(path.parts[-2:]) if path.name == "__init__.py" else path.name


def not_here(report: Path, example: str) -> str:
    return (
        f"{report}: none of its files are in this folder (for example {example}). "
        "Run this from the folder the tests ran in, with --strict globs from there"
    )


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coverage", type=Path, action="append", default=[], metavar="REPORT")
    ap.add_argument("--mutation", "--mutmut-results", type=Path, action="append", default=[], metavar="REPORT")
    ap.add_argument("--strict", action="append", default=[], metavar="GLOB", help="strict files (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="files to leave out (repeatable)")
    ap.add_argument("--lines-only", action="store_true", help="accept coverage reports without branch data")
    ap.add_argument("--require-mutants", action="store_true", help="fail on strict files without a tested mutant")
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
            gate.check_mutants(args.mutation, args.require_mutants)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as err:
        print(f"strict_gate: cannot check: {type(err).__name__}: {err}", file=sys.stderr)
        return 2
    for note in dict.fromkeys(gate.notes):
        print(f"note: {note}")
    for problem in gate.problems:
        print(f"STRICT  {problem}")
    print(f"strict gate: {len(gate.problems)} problem(s)" if gate.problems else "strict gate: OK")
    return 1 if gate.problems else 0


if __name__ == "__main__":
    sys.exit(main())
