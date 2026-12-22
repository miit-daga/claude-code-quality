"""Match the file names used in coverage and mutation reports to source files in the repo.

Tools name the same file in different ways: absolute (Stryker.NET, cargo-llvm-cov), relative to a
sub-project (Vitest in dashboard/), relative to a source root (coverage.py XML), by Go module
path, or by Java package with no folder prefix (JaCoCo, PIT).
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from _files import read_text

JVM_EXTS = {".java", ".kt", ".scala", ".groovy"}
_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.MULTILINE)


def _common_prefix(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    count = 0
    for left, right in zip(a, b):
        if left != right:
            break
        count += 1
    return count


def _shared_suffix(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    """Length of the shorter path when it is the tail of the longer one, else 0."""
    size = min(len(a), len(b))
    return size if a[-size:] == b[-size:] else 0


class SourceIndex:
    def __init__(self, files: list[Path]) -> None:
        self._absolute = {f.resolve(): f for f in files}
        self._by_name: dict[str, list[Path]] = {}
        for f in files:
            self._by_name.setdefault(f.name, []).append(f)
        self._package_dirs: dict[Path, str | None] = {}

    def _package_dir(self, file: Path) -> str | None:
        if file not in self._package_dirs:
            found = _PACKAGE.search(read_text(file)) if file.suffix in JVM_EXTS else None
            self._package_dirs[file] = found[1].replace(".", "/") if found else None
        return self._package_dirs[file]

    def _score(self, name: PurePosixPath, file: Path) -> int:
        # Kotlin may leave the common root package out of the folders, so trust the declaration.
        if self._package_dir(file) == name.parent.as_posix():
            return len(name.parts)
        parts = tuple(p for p in name.parts if p not in ("/", "."))
        return _shared_suffix(parts, file.parts)

    def resolve(self, aliases: list[str], report: Path) -> list[Path]:
        """Files the report entry refers to: usually one, several if it is truly ambiguous."""
        names = [PurePosixPath(alias.replace("\\", "/")) for alias in aliases]
        for name in names:
            if name.is_absolute() and Path(name).resolve() in self._absolute:
                return [self._absolute[Path(name).resolve()]]
        scores: dict[Path, int] = {}
        for name in names:
            for file in self._by_name.get(name.name, []):
                scores[file] = max(scores.get(file, 0), self._score(name, file))
        best = max(scores.values(), default=0)
        return self._closest([f for f, s in scores.items() if s == best > 0], names, report)

    @staticmethod
    def _closest(files: list[Path], names: list[PurePosixPath], report: Path) -> list[Path]:
        """Break ties: the project the report was written in, then the exact name."""
        if len(files) < 2:
            return files
        home = report.resolve().parent.parts
        near = {f: _common_prefix(f.resolve().parts, home) for f in files}
        closest = [f for f in files if near[f] == max(near.values())]
        exact = [f for f in closest if PurePosixPath(f.as_posix()) in names]
        return exact or closest
