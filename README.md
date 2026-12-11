# Dataset Quality API

A backend-only Python application that inspects arbitrary CSV and Excel tables and records findings in SQLite.

## Run it

From the extracted `dps` directory in PowerShell:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Use [Swagger API documentation](http://127.0.0.1:8000/docs) or call the API from a second PowerShell window. Swagger is generated API documentation.

```powershell
$result = curl.exe -sS -F "file=@sample_data/example.csv" http://127.0.0.1:8000/inspections | ConvertFrom-Json
$result.report | ConvertTo-Json -Depth 10
curl.exe -sS "http://127.0.0.1:8000/inspections/$($result.id)/issues"
curl.exe -sS -o quality-report.json "http://127.0.0.1:8000/inspections/$($result.id)/report"
```

The fictional sample contains five rows. CSV row 3 exactly matches row 2. Row 4 repeats the item ID with different stock and stays distinct. Row 5 has an empty location. The report shows five rows checked, one duplicate row flagged, and one missing cell flagged.

## API

| Method and path | Result |
|---|---|
| GET / | JSON service information and links |
| GET /health | Confirms SQLite is reachable |
| POST /inspections | Accepts multipart field `file`, returns inspection ID and summary, with HTTP 201 |
| GET /inspections | Lists inspection metadata, newest first |
| GET /inspections/{id} | Returns an inspection and its summary |
| GET /inspections/{id}/issues | Lists flagged rows with their source positions |
| GET /inspections/{id}/report | Downloads the summary as JSON |

History and issues use `limit` and `offset`. The default limit is 50 and the maximum is 200. The issues route accepts `type=duplicate`, `type=missing_values`, or `type=invalid_row_width`. Missing inspection IDs return 404. Unsupported extensions return 415. Oversized files return 413. Unreadable files and invalid headers return 422. A file with otherwise valid headers can complete successfully and still have row-level findings.

## Processing rules

1. The server reads the multipart upload up to 10 MiB plus one byte. It parses comma-separated UTF-8 CSV files with optional BOM or Excel XLSX/XLSM workbooks. Excel worksheets are read independently, with empty worksheets skipped. Formulas are compared by formula text.
2. Each table uses its first row as headers. Headers must be nonblank and unique after trimming surrounding space. Headers and source values are kept as parsed. Limits are 128 columns, 25,000 total data rows, and 500,000 total cells. Excel's ZIP entries have a separate 64 MiB expanded limit.
3. A missing-value issue lists columns that are absent, empty or whitespace-only in that row. A string such as `NA` stays a literal value. A CSV row of the wrong width, or an Excel row with data beyond the named columns, also receives a width issue. No sequence gaps are inferred without a source of expected records.
4. Duplicate checking compares the full parsed row within its own table. Case, spaces, column order and Excel cell types contribute to equality. CSV quotes delimit fields and are interpreted by the CSV parser. The first occurrence is the reference row. Subsequent exact matches are flagged with that row number. Rows with invalid width are flagged separately and excluded from duplicate comparison.
5. Excel findings use worksheet row numbers. CSV findings use logical record numbers with header row 1. A quoted multiline CSV record uses one record number.
6. Totals include rows inspected, duplicates, rows with missing values, missing cells and invalid-width rows. Each table also has missing counts per column. Categories can overlap because one row can trigger multiple flags.
7. The API saves filenames, timestamps, column names, summary counts and issue details in `dataset_inspections.sqlite3`. It commits the summary and all issues in a single SQLite transaction. The database contains no uploaded files or cell values. A new upload receives its own inspection ID. Set `DATASET_DB` to choose another file path.
8. Downloads contain the quality summary. The application leaves every input row and the original file unchanged. The issue API provides the underlying flags. The service runs locally and has no authentication.

## Source files and verification

- `app/main.py` defines the FastAPI routes, two SQLite tables, and persistence.
- `app/inspection.py` parses CSV and Excel and applies the rules above.
- `sample_data/example.csv` contains fictional inventory data.
- `tests/test_app.py` verifies exact duplicates, blank fields, multiple Excel sheets, typed Excel values, invalid input, report downloads, and history after reopening the database.

Run `python -m pytest -q` from the project directory.
