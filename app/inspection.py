"""Table inspection for uploaded CSV and Excel files.

Finds exact duplicate rows, missing cells and rows whose width does not match the header.
The input is only read. Values are compared exactly as parsed, with no trimming or case folding.
"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any, Iterator

from openpyxl import load_workbook

MAX_ROWS = 25_000
MAX_COLUMNS = 128
MAX_CELLS = 500_000
MAX_HEADER_LENGTH = 128
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024

COUNT_FIELDS = ("rows", "duplicate_rows", "rows_with_missing_values", "missing_cells", "invalid_rows")

Report = dict[str, Any]
Issue = dict[str, Any]


class InvalidDataset(ValueError):
    """The upload cannot be inspected (unreadable file, bad headers, over the size limits)."""


class SizeBudget:
    """Running row and cell count across all tables, so the limits apply to the whole file."""

    def __init__(self) -> None:
        self.rows = 0
        self.cells = 0

    def add_row(self, width: int) -> None:
        self.rows += 1
        self.cells += width
        if self.rows > MAX_ROWS or self.cells > MAX_CELLS:
            raise InvalidDataset("Dataset exceeds 25,000 rows or 500,000 cells.")


def inspect_tables(filename: str, content: bytes) -> tuple[Report, list[Issue]]:
    """Inspect an uploaded file and return (report, issues)."""
    if Path(filename).suffix.lower() == ".csv":
        return _inspect_csv(content)
    return _inspect_excel(content)


def _inspect_csv(content: bytes) -> tuple[Report, list[Issue]]:
    try:
        stream = io.StringIO(content.decode("utf-8-sig"), newline="")
        return _check_tables([("CSV", csv.reader(stream, strict=True), False)])
    except (UnicodeError, csv.Error) as error:
        raise InvalidDataset("Use a well-formed, comma-separated UTF-8 CSV.") from error


def _inspect_excel(content: bytes) -> tuple[Report, list[Issue]]:
    try:
        # An xlsx file is a zip archive, so check the expanded size before parsing it.
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise InvalidDataset("Expanded workbook exceeds 64 MiB.")

        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            tables = []
            for sheet in workbook.worksheets:
                sheet.reset_dimensions()  # some files declare a wrong sheet size
                tables.append((sheet.title, sheet.rows, True))
            return _check_tables(tables)
        finally:
            workbook.close()
    except InvalidDataset:
        raise
    except Exception as error:
        raise InvalidDataset("The Excel workbook could not be read.") from error


def is_blank(value: Any) -> bool:
    """None, an empty string and a whitespace-only string all count as blank."""
    return value is None or (isinstance(value, str) and not value.strip())


def _read_columns(table: str, header: list[Any]) -> list[str]:
    columns = ["" if value is None else str(value) for value in header]
    if not 1 <= len(columns) <= MAX_COLUMNS:
        raise InvalidDataset(f"{table}: expected a header with 1 to {MAX_COLUMNS} columns.")

    names = [column.strip() for column in columns]
    if any(not name or len(name) > MAX_HEADER_LENGTH for name in names) or len(set(names)) != len(names):
        raise InvalidDataset(f"{table}: use unique, nonblank headers up to 128 characters.")
    return columns


def _check_tables(tables: list[tuple[str, Iterator, bool]]) -> tuple[Report, list[Issue]]:
    budget = SizeBudget()
    summaries: list[dict[str, Any]] = []
    issues: list[Issue] = []

    for name, rows, is_excel in tables:
        header = next(rows, ())
        if is_excel:
            header = [cell.value for cell in header]
            while header and header[-1] is None:  # Excel pads the header row with empty cells
                header.pop()
            if not header and not next(rows, None):
                continue  # empty worksheet

        columns = _read_columns(name, header)
        summary, table_issues = _check_rows(name, columns, rows, is_excel, budget)
        summaries.append(summary)
        issues.extend(table_issues)

    if not summaries:
        raise InvalidDataset("The workbook needs at least one worksheet with headers.")

    totals = {field: sum(summary[field] for summary in summaries) for field in COUNT_FIELDS}
    return {"totals": totals, "tables": summaries, "issue_count": len(issues)}, issues


def _check_rows(
    table: str, columns: list[str], rows: Iterator, is_excel: bool, budget: SizeBudget
) -> tuple[dict[str, Any], list[Issue]]:
    width = len(columns)
    summary: dict[str, Any] = {
        "table": table,
        "columns": columns,
        "rows": 0,
        "duplicate_rows": 0,
        "rows_with_missing_values": 0,
        "missing_cells": 0,
        "invalid_rows": 0,
        "missing_by_column": dict.fromkeys(columns, 0),
    }
    issues: list[Issue] = []
    first_seen: dict[tuple, int] = {}

    for row_number, row in enumerate(rows, start=2):  # row 1 is the header
        budget.add_row(max(width, len(row)))
        summary["rows"] += 1

        if is_excel:
            values = [cell.value for cell in row]
            # Excel rows are padded to the sheet width, so only data beyond the header is a problem.
            wrong_width = any(value is not None for value in values[width:])
        else:
            values = row
            wrong_width = bool(values) and len(values) != width

        location = {"table": table, "row_number": row_number}

        if wrong_width:
            summary["invalid_rows"] += 1
            issues.append({
                **location,
                "type": "invalid_row_width",
                "expected_columns": width,
                "actual_columns": len(values),
            })

        missing = [
            column for index, column in enumerate(columns)
            if index >= len(values) or is_blank(values[index])
        ]
        if missing:
            summary["rows_with_missing_values"] += 1
            summary["missing_cells"] += len(missing)
            for column in missing:
                summary["missing_by_column"][column] += 1
            issues.append({**location, "type": "missing_values", "columns": missing})

        if wrong_width:
            continue  # rows with the wrong width are not compared for duplicates

        # Excel keys include the cell type, so the number 3 and the text "3" stay different.
        if is_excel:
            key = tuple((cell.data_type, cell.value) for cell in row[:width])
            key += (("n", None),) * (width - len(key))
        else:
            key = tuple(values)

        if key in first_seen:
            summary["duplicate_rows"] += 1
            issues.append({**location, "type": "duplicate", "first_row_number": first_seen[key]})
        else:
            first_seen[key] = row_number

    return summary, issues
