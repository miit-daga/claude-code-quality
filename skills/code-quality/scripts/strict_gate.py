#!/usr/bin/env python3
"""Strict profile for part of a Python project: 100% line and branch coverage, zero surviving mutants.

The Standard gates (coverage >= 70%, mutation >= 80%) apply to the whole package. The files
matched by --strict (for example payments, auth or redaction code) are held to the Strict
profile instead, so a single untested line or surviving mutant there fails the build.
coverage.py and mutmut only have project-wide thresholds; this script adds the per-path one.

Usage:
  python strict_gate.py --coverage coverage.json --strict 'src/pkg/core/*' [--strict ...]
  python strict_gate.py --mutmut-results mutmut-results.txt --strict 'src/pkg/core/*'

--mutmut-results is the output of `mutmut results` (one `name: status` line per mutant).
Exit code 1 on any failure, 0 otherwise.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path

FAILING_STATUSES = {"survived", "no tests"}


def is_strict(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, g) for g in globs)


def module_prefix(glob: str) -> str:
    """'src/pkg/core/*' -> 'pkg.core.'; 'src/pkg/log.py' -> 'pkg.log.'"""
    path = glob.removeprefix("src/").removesuffix("*").removesuffix(".py").rstrip("/")
    return path.replace("/", ".") + "."


def check_coverage(report: Path, globs: list[str]) -> list[str]:
    files = json.loads(report.read_text())["files"]
    problems = []
    for path, data in sorted(files.items()):
        if not is_strict(path, globs):
            continue
        summary = data["summary"]
        if summary["missing_lines"] or summary["missing_branches"] or summary["num_partial_branches"]:
            problems.append(
                f"{path}: strict file not fully covered "
                f"(missing lines {data.get('missing_lines', [])}, "
                f"missing branches {data.get('missing_branches', [])})"
            )
    return problems


def check_mutants(results: Path, globs: list[str]) -> list[str]:
    prefixes = [module_prefix(g) for g in globs]
    problems = []
    for line in results.read_text().splitlines():
        name, _, status = line.strip().partition(": ")
        if status in FAILING_STATUSES and any(name.startswith(p) for p in prefixes):
            problems.append(f"{name}: {status} (strict modules allow no surviving mutants)")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--coverage", type=Path, help="coverage.json from coverage.py")
    parser.add_argument("--mutmut-results", type=Path, help="output of `mutmut results`")
    parser.add_argument("--strict", action="append", default=[], metavar="GLOB", help="strict file glob")
    args = parser.parse_args()
    if not args.strict or not (args.coverage or args.mutmut_results):
        parser.error("give --strict and at least one of --coverage / --mutmut-results")

    problems: list[str] = []
    if args.coverage:
        problems += check_coverage(args.coverage, args.strict)
    if args.mutmut_results:
        problems += check_mutants(args.mutmut_results, args.strict)
    for problem in problems:
        print(f"STRICT  {problem}")
    if problems:
        print(f"strict gate: {len(problems)} problem(s)")
        return 1
    print("strict gate: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
