# Sales order processor

## Start the app

Open PowerShell in the project folder. Install dependencies once, then start the server.

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open [the dashboard](http://127.0.0.1:8000/), then click **Try sample data**. An empty database should save 59 of 66 sample rows, reject 5, and skip 2 duplicate IDs. If you already ran the sample, previously saved IDs are skipped too. Upload history lets you reopen the first results. Open [Swagger](http://127.0.0.1:8000/docs) to call the API directly.

## Use your own file

1. Put these headers in the first row of a UTF-8 CSV or the first sheet of an Excel workbook.
   `order_id,customer_name,email,product,quantity,unit_price,order_date`
2. Add `category` and `region` if available. Example row for just the required columns:
   `ORD-1001,Ada Rao,ada@example.com,Notebook,2,12.50,2025-01-15`
3. Choose a CSV, XLSX, or XLSM file and select **Process file**. The default size limit is 10 MB.
4. Review the counts, then use **Show** to switch between cleaned orders, rejected-row errors, warnings, skipped duplicates, missing fields, and every finding. Use the source-row number to locate the input data. The table displays 10 results per page.
5. Download the selected upload's issue log or view its JSON report. The Excel workbook summarizes all uploads.

## What happens behind the dashboard

- `app/dashboard.html` contains the browser interface with inline CSS and JavaScript. FastAPI serves it at `/` and serves the bundled sample at `/sample.csv`. The demo fetches that sample and uses the same multipart upload request as a file selected on your computer. It writes to the same SQLite database.
- The form calls `POST /uploads` with one multipart field named `file`. The server checks size and format. The pipeline commits an upload audit entry before parsing so parsing failures can appear in upload history.
- The ingestion service reads the first sheet for Excel, parses file values as text, and normalizes headers. It recognizes alternatives such as Qty, Price, and Date. It drops fully blank rows while keeping source-row references.
- The cleaning service standardizes spaces and common empty markers, normalizes order IDs and email addresses, validates quantities, prices and dates, and calculates each line total from quantity and unit price. Blank optional values remain visible as warnings. An error on a required value blocks the row.
- The pipeline checks order IDs in the file and against stored orders. Repeated IDs are skipped. Matching purchase details under different IDs are recorded as possible duplicates and may still be saved. The same upload can have several findings per source row.
- SQLite stores file state and counters in `uploads`, accepted orders in `records`, and findings in `issues`. Each order ID has a database uniqueness constraint. SQLAlchemy supplies database sessions. The default database is `data_processing.db` in the server's working directory.
- The dashboard loads `GET /uploads` for history and reads the selected upload's details and JSON report. The records table uses `GET /records?upload_id=...`. The findings table uses `GET /uploads/{id}/issues` and passes the selected severity or issue type to the server. Filenames, data values, and error text are rendered as text.
- The analytics service computes saved order count, units, revenue and trends from stored records. The report also contains grouped analytics by category and region, monthly totals, product and customer rankings, and quality results. Individual upload reports include only the selected upload's saved records.
- Sequence gaps are inferred from adjacent numeric IDs with matching prefixes. Large jumps create separate sequences using `MAX_GAP_SPAN` (default 50). An ID may appear as a gap if its input row was rejected. IDs beyond the observed endpoints require a separate source of expected IDs.
- `DATABASE_URL` overrides the SQLite location and `MAX_UPLOAD_MB` overrides the upload size. The schema is designed for sales orders, and imports run synchronously. Dates with ambiguous numeric formats are parsed month-first. The app is intended to run locally.

## Verify

```powershell
python -m pytest -q
```

The dashboard workflow test checks the homepage and sample responses, imports the bundled CSV, then verifies persisted records, rejected rows, duplicate counts, a missing ID, and issue downloads. Other tests cover Excel, validation, exports, and API filters.
