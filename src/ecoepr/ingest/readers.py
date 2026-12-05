"""Reading CSV and XLSX, with a whole-file content hash.

The hash is the point. `SourceDocument.sha256` is what the audit pack cites, so
a producer challenged on a filed figure can show which exact bytes produced it.
Hashing rows individually - which the earlier implementation of this product
did - supports deduplication but cannot answer "which file was this?".

Values come back as the file wrote them: strings from CSV, native types from
XLSX. Nothing is coerced here. Coercion is a rule's job, and a rule has to be
able to see that the quantity cell said "twelve".
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path

CHUNK = 1 << 20

#: Row numbers are 1-based and count the header, so the first data row is 2 -
#: the number a user sees in Excel.
FIRST_DATA_ROW = 2


@dataclass(frozen=True, slots=True)
class FileRead:
    path: Path
    sha256: str
    rows: list[dict]

    @property
    def filename(self) -> str:
        return self.path.name

    @property
    def row_count(self) -> int:
        return len(self.rows)


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def read_tabular(path: str | Path) -> FileRead:
    """Read a CSV or XLSX into row dicts, each carrying its `_row_number`."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        rows = _read_csv(path)
    elif suffix in (".xlsx", ".xlsm"):
        rows = _read_xlsx(path)
    else:
        raise ValueError(
            f"unsupported file type {suffix!r} for {path.name}; expected .csv or .xlsx"
        )
    return FileRead(path=path, sha256=file_sha256(path), rows=rows)


def _read_csv(path: Path) -> list[dict]:
    # utf-8-sig: Excel on Windows writes a BOM, which otherwise becomes part of
    # the first header name and breaks every lookup against it.
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for offset, row in enumerate(reader):
            cleaned = {
                _norm_header(key): _blank_to_none(value)
                for key, value in row.items()
                if key is not None
            }
            cleaned["_row_number"] = FIRST_DATA_ROW + offset
            rows.append(cleaned)
    return rows


def _read_xlsx(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[workbook.sheetnames[0]]
        iterator = sheet.iter_rows(values_only=True)
        try:
            header_row = next(iterator)
        except StopIteration:
            return []
        headers = [_norm_header(h) for h in header_row]

        rows = []
        for offset, values in enumerate(iterator):
            if values is None or all(v is None for v in values):
                continue  # trailing blank rows are an artefact of Excel, not data
            row = {
                header: _blank_to_none(value)
                for header, value in zip(headers, values)
                if header
            }
            row["_row_number"] = FIRST_DATA_ROW + offset
            rows.append(row)
        return rows
    finally:
        workbook.close()


def _norm_header(header: object) -> str:
    if header is None:
        return ""
    return str(header).strip().lower().replace(" ", "_")


def _blank_to_none(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value
