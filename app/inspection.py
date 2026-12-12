"""Read CSV and Excel files and flag problems in their rows."""

import csv
import io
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
            rows = csv.reader(stream, strict=True)
            return check_rows([("CSV", rows, False)])
        except (UnicodeError, csv.Error) as error:
            raise InvalidDataset("Use a well-formed, comma-separated UTF-8 CSV.") from error

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise InvalidDataset("Expanded workbook exceeds 64 MiB.")
        workbook = load_workbook(
            io.BytesIO(content), read_only=True, data_only=False, keep_links=False
        )
        try:
            # Some Excel files report the wrong number of rows or columns.
            for sheet in workbook.worksheets:
                sheet.reset_dimensions()
            tables = ((sheet.title, sheet.rows, True) for sheet in workbook.worksheets)
            return check_rows(tables)
        finally:
            workbook.close()
    except InvalidDataset:
        raise
    except Exception as error:
        raise InvalidDataset("The Excel workbook could not be read.") from error


def is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def check_rows(tables):
    issues = []
    summaries = []
    total_rows = 0
    total_cells = 0
    for name, rows, is_excel in tables:
        header = next(rows, ())
        if is_excel:
            header = [cell.value for cell in header]
            while header and header[-1] is None:
                header.pop()
        if is_excel and not header and not next(rows, None):
            continue
        columns = [str(value) if value is not None else "" for value in header]
        column_count = len(columns)
        if not 1 <= column_count <= MAX_COLUMNS:
            raise InvalidDataset(f"{name}: expected a header with 1 to {MAX_COLUMNS} columns.")
        header_names = [column.strip() for column in columns]
        invalid_header = any(not column or len(column) > 128 for column in header_names)
        repeated_header = len(set(header_names)) != column_count
        if invalid_header or repeated_header:
            raise InvalidDataset(f"{name}: use unique, nonblank headers up to 128 characters.")

        summary = {
            "table": name,
            "columns": columns,
            "rows": 0,
            "duplicate_rows": 0,
            "rows_with_missing_values": 0,
            "missing_cells": 0,
            "invalid_rows": 0,
            "missing_by_column": dict.fromkeys(columns, 0),
        }
        first_occurrence = {}
        # Row 1 is the header.
        for row_number, row in enumerate(rows, 2):
            total_rows += 1
            total_cells += max(column_count, len(row))
            if total_rows > MAX_ROWS or total_cells > MAX_CELLS:
                raise InvalidDataset("Dataset exceeds 25,000 rows or 500,000 cells.")
            summary["rows"] += 1
            if is_excel:
                values = [cell.value for cell in row]
                wrong_width = any(value is not None for value in values[column_count:])
            else:
                values = row
                wrong_width = bool(values) and len(values) != column_count

            location = {"table": name, "row_number": row_number}
            if wrong_width:
                summary["invalid_rows"] += 1
                issues.append({
                    **location,
                    "type": "invalid_row_width",
                    "expected_columns": column_count,
                    "actual_columns": len(values),
                })

            missing_columns = []
            for index, column in enumerate(columns):
                if index >= len(values) or is_blank(values[index]):
                    missing_columns.append(column)
                    summary["missing_by_column"][column] += 1
            if missing_columns:
                summary["rows_with_missing_values"] += 1
                summary["missing_cells"] += len(missing_columns)
                issues.append({**location, "type": "missing_values", "columns": missing_columns})

            if wrong_width:
                continue

            # Use the original values. Trimming text here would change which rows match.
            if is_excel:
                row_key = tuple((cell.data_type, cell.value) for cell in row[:column_count])
                row_key += (("n", None),) * (column_count - len(row_key))
            else:
                row_key = tuple(values)

            if row_key in first_occurrence:
                summary["duplicate_rows"] += 1
                issues.append({
                    **location,
                    "type": "duplicate",
                    "first_row_number": first_occurrence[row_key],
                })
            else:
                first_occurrence[row_key] = row_number
        summaries.append(summary)
    if not summaries:
        raise InvalidDataset("The workbook needs at least one worksheet with headers.")
    count_fields = ("rows", "duplicate_rows", "rows_with_missing_values", "missing_cells", "invalid_rows")
    totals = {}
    for field in count_fields:
        totals[field] = sum(summary[field] for summary in summaries)
    return {"totals": totals, "tables": summaries, "issue_count": len(issues)}, issues
