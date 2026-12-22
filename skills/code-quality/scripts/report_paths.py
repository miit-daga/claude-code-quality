"""Match the file names used in coverage and mutation reports to source files in the repo.

Tools name the same file in different ways: absolute (Stryker.NET, cargo-llvm-cov), relative to a
sub-project (Vitest in dashboard/), relative to a source root (coverage.py XML), by Go module
path, or by Java package with no folder prefix (JaCoCo, PIT).

A wrong match would judge a file by another file's data, so exact matches come first, and a name
that still fits several files is returned as all of them for the caller to refuse.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from _files import read_text

JVM_EXTS = {".java", ".kt", ".scala", ".groovy"}
_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.MULTILINE)
_GO_MODULE = re.compile(r"^module\s+\"?([^\s\"]+)", re.MULTILINE)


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


def _starts_with(name: PurePosixPath, module: str) -> bool:
    return module in map(str, name.parents)


def _parents(folder: Path, top: Path) -> list[Path]:
    """`folder` and the folders above it, up to `top`; only `top` when it is outside."""
    above = [folder, *folder.parents]
    return above[: above.index(top) + 1] if top in above else [top]


class SourceIndex:
    def __init__(self, files: list[Path]) -> None:
        self._top = Path.cwd().resolve()
        self._absolute = {f.resolve(): f for f in files}
        self._by_name: dict[str, list[Path]] = {}
        for f in files:
            self._by_name.setdefault(f.name, []).append(f)
        self._package_dirs: dict[Path, str | None] = {}
        self._go_modules = self._find_go_modules(files)
        self._resolved: dict[tuple[tuple[str, ...], Path, bool], list[Path] | None] = {}

    def _find_go_modules(self, files: list[Path]) -> list[tuple[str, Path]]:
        folders = {folder for f in files if f.suffix == ".go" for folder in _parents(f.resolve().parent, self._top)}
        found = []
        for folder in folders:
            declared = _GO_MODULE.search(read_text(folder / "go.mod")) if (folder / "go.mod").is_file() else None
            if declared:
                found.append((declared[1], folder))
        return sorted(found)

    def _package_dir(self, file: Path) -> str | None:
        if file not in self._package_dirs:
            found = _PACKAGE.search(read_text(file)) if file.suffix in JVM_EXTS else None
            self._package_dirs[file] = found[1].replace(".", "/") if found else None
        return self._package_dirs[file]

    def resolve(self, aliases: tuple[str, ...], report: Path, exact: bool = False) -> list[Path] | None:
        """Files the report entry may refer to: several when it is ambiguous, [] for a real file
        that is not source here (git-ignored, for example), None when it can't be found.

        With `exact`, only a path from the report's project folder counts, never a matching tail.
        """
        key = (aliases, report, exact)
        if key not in self._resolved:
            names = [PurePosixPath(alias.replace("\\", "/")) for alias in aliases]
            located = self._located(names, report)
            if located is None:
                located = None if exact else self._by_package(names, report) or self._by_tail(names) or None
            self._resolved[key] = located
        return self._resolved[key]

    def _located(self, names: list[PurePosixPath], report: Path) -> list[Path] | None:
        """The file at that very path: absolute, inside its Go module, or from a folder above the report."""
        found = self._existing([Path(n) for n in names if n.is_absolute()])
        if found is not None:
            return found
        relative = [n for n in names if not n.is_absolute()]
        in_module = self._in_go_module(relative, report)
        if in_module is not None:
            return in_module
        for folder in _parents(report.resolve().parent, self._top):
            found = self._existing([folder / name for name in relative])
            if found is not None:
                return found
        return None

    def _in_go_module(self, names: list[PurePosixPath], report: Path) -> list[Path] | None:
        """The file in the module its import path names, None if that is no module here."""
        inside = [(m, folder / n.relative_to(m)) for m, folder in self._go_modules for n in names if _starts_with(n, m)]
        if not inside:
            return None
        module = max((m for m, _ in inside), key=len)
        # Copies of a module share its path. Only the one the report was written in is certain.
        copies = [folder for m, folder in self._go_modules if m == module]
        around = [folder for folder in copies if folder in _parents(report.resolve().parent, self._top)]
        home = max(around, key=lambda folder: len(folder.parts), default=None)
        paths = [path for m, path in inside if m == module and (home is None or path.is_relative_to(home))]
        return self._existing(paths) or []

    def _existing(self, paths: list[Path]) -> list[Path] | None:
        on_disk = {p.resolve() for p in paths if p.is_file()}
        if not on_disk:
            return None
        return [self._absolute[p] for p in sorted(on_disk) if p in self._absolute]

    def _by_package(self, names: list[PurePosixPath], report: Path) -> list[Path]:
        """JVM reports name the package, not the folder. Kotlin may even leave the common root
        package out of the folders, so trust the declaration. The same class in several modules
        belongs to the module the report was written in."""
        files = [f for n in names for f in self._by_name.get(n.name, []) if self._package_dir(f) == n.parent.as_posix()]
        home = report.resolve().parent.parts
        near = {f: _common_prefix(f.resolve().parts, home) for f in files}
        return [f for f in near if near[f] == max(near.values())]

    def _by_tail(self, names: list[PurePosixPath]) -> list[Path]:
        scores: dict[Path, int] = {}
        for name in names:
            parts = tuple(p for p in name.parts if p != "/")
            for file in self._by_name.get(name.name, []):
                scores[file] = max(scores.get(file, 0), _shared_suffix(parts, file.parts))
        best = max(scores.values(), default=0)
        return [f for f, score in scores.items() if score == best > 0]
