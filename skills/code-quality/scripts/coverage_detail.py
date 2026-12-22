"""Uncovered lines and branches per file, for gates that need every gap (strict_gate.py).

coverage_formats.py answers "was this line run at all?", which is what CRAP needs. This module
keeps what that drops: branch data, and a second record of the same line that was NOT covered
(a Go block starting on a covered line, a C# lambda, the same class name in two JaCoCo groups).
A line counts as missed when any record of it is missed, so a gap is never hidden.

Formats: lcov, Cobertura XML, JaCoCo/Kover XML, Clover XML, Go cover profiles and coverage.py's
coverage.json. Go and PHPUnit's Clover have no branches per line: Go has none at all, and
PHPUnit gives a total per file (branch_rate).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FileDetail:
    aliases: list[str]  # the ways this report may be naming the file
    missed: set[int] = field(default_factory=set)
    branches: dict[int, tuple[int, int]] = field(default_factory=dict)  # line -> (covered, total)
    # The report's own figures (0 to 1), a backstop for gaps it counts but gives no line for.
    line_rate: float = 1.0
    branch_rate: float | None = None

    def add_line(self, line: int, hit: bool) -> None:
        if not hit:
            self.missed.add(line)

    def add_branch(self, line: int, covered: int, total: int) -> None:
        if not total:
            return
        known = self.branches.get(line)
        if known is None or covered * known[1] < known[0] * total:  # keep the worst record
            self.branches[line] = (covered, total)

    def partial_branches(self) -> dict[int, tuple[int, int]]:
        return {line: seen for line, seen in sorted(self.branches.items()) if seen[0] < seen[1]}


@dataclass
class DetailReport:
    kind: str
    files: list[FileDetail]
    # False only when the report could have had branch data and does not.
    branches_measured: bool = True


def _any_branches(files: list[FileDetail]) -> bool:
    return any(f.branches or f.branch_rate is not None for f in files)


def _lcov(text: str) -> DetailReport:
    lines: dict[str, dict[int, bool]] = {}
    totals: dict[str, dict[str, int]] = {}
    arms: dict[str, dict[tuple[int, str], bool]] = {}
    current = ""
    for raw in text.splitlines():
        kind, _, value = raw.partition(":")
        if kind == "SF":
            current = value.strip()
            lines.setdefault(current, {})
            arms.setdefault(current, {})
        elif kind in ("LF", "LH"):
            seen_totals = totals.setdefault(current, {})
            seen_totals[kind] = max(seen_totals.get(kind, 0), int(value))
        elif kind == "DA":
            num, hits = value.split(",")[:2]
            seen = lines[current]
            seen[int(num)] = seen.get(int(num), False) or float(hits) > 0
        elif kind == "BRDA":
            location, taken = value.rsplit(",", 1)
            num, arm = location.split(",", 1)
            key = (int(num), arm)
            arms[current][key] = arms[current].get(key, False) or taken.strip() not in ("-", "0")
    files = []
    for path, seen in lines.items():
        detail = FileDetail([path], {n for n, hit in seen.items() if not hit})
        found, run = (totals.get(path, {}).get(k, 0) for k in ("LF", "LH"))
        if not seen and run < found:  # totals without line records
            detail.line_rate = run / found
        by_line: dict[int, list[bool]] = {}
        for (num, _arm), hit in arms[path].items():
            by_line.setdefault(num, []).append(hit)
        for num, hit_arms in by_line.items():
            detail.add_branch(num, sum(hit_arms), len(hit_arms))
        files.append(detail)
    return DetailReport("lcov", files, _any_branches(files))


def _go_profile(text: str) -> DetailReport:
    blocks: dict[tuple[str, int, int, str], bool] = {}
    for raw in text.splitlines():
        if not raw.strip() or raw.startswith("mode:"):
            continue
        location, statements, count = raw.rsplit(" ", 2)
        path, span = location.rsplit(":", 1)
        if int(statements) == 0:
            continue
        start, end = (int(point.split(".")[0]) for point in span.split(","))
        key = (path, start, end, span)  # -coverpkg lists a block once per test binary
        blocks[key] = blocks.get(key, False) or int(count) > 0
    files: dict[str, FileDetail] = {}
    for (path, start, end, _span), hit in blocks.items():
        detail = files.setdefault(path, FileDetail([path]))
        for line in range(start, end + 1):
            detail.add_line(line, hit)
    return DetailReport("Go cover profile", list(files.values()))


def _coverage_py(text: str) -> DetailReport:
    data = json.loads(text)
    if not isinstance(data.get("files"), dict):
        raise ValueError(
            "unrecognised coverage JSON. Use coverage.py's coverage.json, lcov, Cobertura, JaCoCo, "
            "Clover or a Go cover profile (Vitest and Jest: add the lcov reporter)"
        )
    files = []
    for path, entry in data["files"].items():
        detail = FileDetail([path], set(entry["missing_lines"]))
        missing = [source for source, _target in entry.get("missing_branches", [])]
        executed = [source for source, _target in entry.get("executed_branches", [])]
        for line in {*missing, *executed}:
            hit = executed.count(line)
            detail.add_branch(line, hit, hit + missing.count(line))
        files.append(detail)
    return DetailReport("coverage.py", files, bool(data.get("meta", {}).get("branch_coverage")))


def _cobertura_line(detail: FileDetail, line: ET.Element) -> None:
    number = int(line.get("number", "0"))
    detail.add_line(number, int(line.get("hits", "0")) > 0)
    condition = re.search(r"\((\d+)/(\d+)\)", line.get("condition-coverage", ""))
    if condition:
        detail.add_branch(number, int(condition[1]), int(condition[2]))


def _cobertura_class(detail: FileDetail, cls: ET.Element) -> None:
    listed = cls.findall("lines/line")
    own_lines = listed or list(cls.iter("line"))
    all_hit = all(int(line.get("hits", "0")) for line in own_lines)
    line_rate, branch_rate = (float(cls.get(k) or default) for k, default in (("line-rate", 1), ("branch-rate", 0)))
    # Nothing to run: Vitest rates a types-only file 0, with no lines of its own and at most a
    # made-up method that counts as hit.
    if not listed and all_hit and line_rate == 0:
        return
    for line in own_lines:
        _cobertura_line(detail, line)
    if line_rate < 1 and all_hit:
        # dotnet-coverage: `{ get; set; }` with an unused setter is a hit line in the class list,
        # and a miss only in the method list. (Istanbul puts function hits there, so it is not
        # read unless the class admits to a gap.)
        for line in cls.iterfind("methods/method/lines/line"):
            _cobertura_line(detail, line)
        detail.line_rate = min(detail.line_rate, line_rate)
    # Istanbul drops the branches of a statement's continuation lines, but still counts them in
    # the rate. A rate of 0 is what several tools write for "no branches", so it proves nothing.
    if 0 < branch_rate < 1:
        detail.branch_rate = min(branch_rate, detail.branch_rate or 1.0)


def _cobertura(root: ET.Element) -> DetailReport:
    sources = [s.text.strip().rstrip("/\\") for s in root.iter("source") if s.text]
    files: dict[str, FileDetail] = {}
    for cls in root.iter("class"):
        name = cls.get("filename", "")
        detail = files.setdefault(name, FileDetail([f"{s}/{name}" for s in sources] + [name]))
        _cobertura_class(detail, cls)
    found = list(files.values())
    return DetailReport("Cobertura", found, _any_branches(found))


def _jacoco(root: ET.Element) -> DetailReport:
    files = []
    for package in root.iter("package"):
        for source in package.iter("sourcefile"):
            detail = FileDetail([f"{package.get('name', '')}/{source.get('name', '')}".lstrip("/")])
            for line in source.iter("line"):
                number = int(line.get("nr", "0"))
                detail.add_line(number, int(line.get("ci", "0")) > 0)
                covered = int(line.get("cb", "0"))
                detail.add_branch(number, covered, covered + int(line.get("mb", "0")))
            files.append(detail)
    return DetailReport("JaCoCo", files)  # always measures branches; none listed means none exist


def _clover_metrics(detail: FileDetail, file: ET.Element) -> None:
    metrics = file.find("metrics")
    if metrics is None:
        return
    statements, run = (int(metrics.get(k, "0")) for k in ("statements", "coveredstatements"))
    if run < statements:
        detail.line_rate = run / statements
    total, covered = (int(metrics.get(k, "0")) for k in ("conditionals", "coveredconditionals"))
    per_line = [
        (int(line.get("num", "0")), int(line.get("truecount", "0")), int(line.get("falsecount", "0")))
        for line in file.iter("line")
        if line.get("type") == "cond"
    ]
    # Istanbul writes covered/uncovered arms as truecount/falsecount; OpenClover writes how often
    # the condition was true/false. Use them per line only when they add up to the file's totals.
    if sum(t for _, t, _ in per_line) == covered and sum(t + f for _, t, f in per_line) == total:
        for number, hit, not_hit in per_line:
            detail.add_branch(number, hit, hit + not_hit)
    elif total:
        detail.branch_rate = covered / total


def _clover(root: ET.Element) -> DetailReport:
    files = []
    for file in root.iter("file"):
        detail = FileDetail([file.get("path") or file.get("name", "")])
        for line in file.iter("line"):
            if line.get("type") != "method":
                detail.add_line(int(line.get("num", "0")), int(line.get("count", "0")) > 0)
        _clover_metrics(detail, file)
        files.append(detail)
    return DetailReport("Clover", files, _any_branches(files))


def _xml(text: str) -> DetailReport:
    root = ET.fromstring(text)
    if root.tag == "report":
        return _jacoco(root)
    return _clover(root) if root.find("project") is not None else _cobertura(root)


def load_detail(path: Path) -> DetailReport:
    """Parse any supported report. Raises ValueError when nothing in it can be recognised."""
    text = path.read_text(encoding="utf-8-sig", errors="replace").lstrip()
    if text.startswith("<"):
        report = _xml(text)
    elif text.startswith("mode:"):
        report = _go_profile(text)
    elif text.startswith("{"):
        report = _coverage_py(text)
    else:
        report = _lcov(text)
    if not report.files:
        raise ValueError("no source files found in it (empty or unsupported coverage report)")
    return report
