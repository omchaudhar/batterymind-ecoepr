"""Loading a directory of source files.

Used by the CLI and the tests. Files are recognised by name - the real import
screen asks the user which kind each file is (PRD screen 1), and that is the
right behaviour there; guessing from filenames is only acceptable for a
generated fixture.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..enums import SourceKind, SourceSystem
from ..models import SourceDocument
from .loaders import load_lines, load_master, load_production

#: Filename stem fragment -> how to load it. Checked in order.
_RECOGNISED: tuple[tuple[str, SourceKind, SourceSystem | None], ...] = (
    ("battery_master", SourceKind.DATASHEET, None),
    ("master", SourceKind.DATASHEET, None),
    ("sales", SourceKind.SALES_EXPORT, SourceSystem.SALES),
    ("invoice", SourceKind.INVOICE, SourceSystem.INVOICE),
    ("build", SourceKind.BUILD_SHEET, SourceSystem.PRODUCTION),
    ("production", SourceKind.BUILD_SHEET, SourceSystem.PRODUCTION),
)


class FixtureError(ValueError):
    pass


def classify(path: Path) -> tuple[SourceKind, SourceSystem | None] | None:
    stem = path.stem.lower()
    for fragment, kind, system in _RECOGNISED:
        if fragment in stem:
            return kind, system
    return None


def load_directory(conn: sqlite3.Connection, directory: str | Path) -> list[SourceDocument]:
    """Load every recognised file in a directory. Master first, then lines."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FixtureError(f"not a directory: {directory}")

    candidates = sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in (".csv", ".xlsx", ".xlsm")
    )
    if not candidates:
        raise FixtureError(f"no CSV or XLSX files in {directory}")

    masters: list[Path] = []
    lines: list[tuple[Path, SourceKind, SourceSystem]] = []
    for path in candidates:
        classified = classify(path)
        if classified is None:
            continue
        kind, system = classified
        if system is None:
            masters.append(path)
        else:
            lines.append((path, kind, system))

    # The master has to exist before lines can resolve against it. It is
    # returned among the inputs too: it supplies every pack weight, so a run
    # that did not cite it would leave the most consequential input off its
    # own audit trail.
    documents: list[SourceDocument] = []
    for path in masters:
        documents.append(load_master(conn, path))

    for path, kind, system in lines:
        if system is SourceSystem.PRODUCTION:
            documents.append(load_production(conn, path))
        else:
            documents.append(load_lines(conn, path, kind, system))

    if not documents:
        raise FixtureError(
            f"no sales, invoice or production files recognised in {directory}"
        )
    return documents
