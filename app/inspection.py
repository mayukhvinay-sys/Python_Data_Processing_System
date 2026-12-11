"""Read tabular files and report findings without rewriting their values."""

import csv
import io
import json
import zipfile
from pathlib import Path

from openpyxl import load_workbook

MAX_ROWS = 25_000
MAX_COLUMNS = 128
MAX_CELLS = 500_000
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024


class InvalidDataset(ValueError):
    pass


def inspect_tables(filename, content):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        try:
            stream = io.StringIO(content.decode("utf-8-sig"), newline="")
            return inspect([("CSV", csv.reader(stream, strict=True), False)])
        except (UnicodeError, csv.Error) as error:
            raise InvalidDataset("Use a well-formed, comma-separated UTF-8 CSV.") from error

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise InvalidDataset("Expanded workbook exceeds 64 MiB.")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            # Read actual worksheet rows even when the file declares incorrect dimensions.
            for sheet in workbook.worksheets:
                sheet.reset_dimensions()
            return inspect((sheet.title, sheet.rows, True) for sheet in workbook.worksheets)
        finally:
            workbook.close()
    except InvalidDataset:
        raise
    except Exception as error:
        raise InvalidDataset("The Excel workbook could not be read.") from error


def is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def inspect(tables):
    issues = []
    summaries = []
    total_rows = total_cells = 0
    for name, rows, excel in tables:
        header = next(rows, ())
        if excel:
            header = [cell.value for cell in header]
            while header and header[-1] is None:
                header.pop()
        if not header and excel and not next(rows, None):
            continue
        labels = [str(value) if value is not None else "" for value in header]
        if not 1 <= len(labels) <= MAX_COLUMNS:
            raise InvalidDataset(f"{name}: expected a header with 1 to {MAX_COLUMNS} columns.")
        header_names = [label.strip() for label in labels]
        if any(not label or len(label) > 128 for label in header_names) or len(set(header_names)) != len(labels):
            raise InvalidDataset(f"{name}: use unique, nonblank headers up to 128 characters.")

        summary = {
            "table": name, "columns": labels, "rows": 0, "duplicate_rows": 0,
            "rows_with_missing_values": 0, "missing_cells": 0, "invalid_rows": 0,
            "missing_by_column": dict.fromkeys(labels, 0),
        }
        first_occurrence = {}
        for row_number, row in enumerate(rows, 2):
            total_rows += 1
            total_cells += max(len(labels), len(row))
            if total_rows > MAX_ROWS or total_cells > MAX_CELLS:
                raise InvalidDataset("Dataset exceeds 25,000 rows or 500,000 cells.")
            summary["rows"] += 1
            values = [cell.value for cell in row] if excel else row
            extra = values[len(labels):]
            bad_width = (
                any(value is not None for value in extra)
                if excel
                else bool(values) and len(values) != len(labels)
            )
            location = {"table": name, "row_number": row_number}
            if bad_width:
                summary["invalid_rows"] += 1
                issues.append({**location, "type": "invalid_row_width", "expected_columns": len(labels),
                               "actual_columns": len(values)})
            blanks = [
                label for i, label in enumerate(labels)
                if i >= len(values) or is_blank(values[i])
            ]
            if blanks:
                summary["rows_with_missing_values"] += 1
                summary["missing_cells"] += len(blanks)
                for label in blanks:
                    summary["missing_by_column"][label] += 1
                issues.append({**location, "type": "missing_values", "columns": blanks})
            if not bad_width:
                if excel:
                    # The Excel cell type distinguishes formulas and error cells from literal text.
                    identity = tuple((cell.data_type, cell.value) for cell in row[:len(labels)])
                    identity += (("n", None),) * (len(labels) - len(identity))
                else:
                    identity = tuple(values)
                if identity in first_occurrence:
                    summary["duplicate_rows"] += 1
                    issues.append({**location, "type": "duplicate",
                                   "first_row_number": first_occurrence[identity]})
                else:
                    first_occurrence[identity] = row_number
        summaries.append(summary)
    if not summaries:
        raise InvalidDataset("The workbook needs at least one worksheet with headers.")
    totals = {name: sum(sheet[name] for sheet in summaries) for name in
              ("rows", "duplicate_rows", "rows_with_missing_values", "missing_cells", "invalid_rows")}
    return {"totals": totals, "tables": summaries, "issue_count": len(issues)}, issues


def encode(value):
    return json.dumps(value, ensure_ascii=True)
