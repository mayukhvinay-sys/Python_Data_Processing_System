"""Python Data Processing System: FastAPI backend.

Uploaded CSV/Excel files are inspected for duplicate rows and missing cells, and the findings
are stored in SQLite. Uploaded files and cell values are never modified or stored.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Iterator, Literal
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from app.inspection import MAX_FILE_BYTES, InvalidDataset, inspect_tables

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xlsm"}
MAX_OFFSET = 2**63 - 1  # SQLite's largest integer

# One row per inspection, one row per finding. Only counts, row numbers and column names
# are stored, never the uploaded data.
SCHEMA = """
CREATE TABLE IF NOT EXISTS inspections (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    created_at TEXT NOT NULL,
    report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inspection_issues (
    inspection_id TEXT NOT NULL REFERENCES inspections(id),
    position INTEGER NOT NULL,
    type TEXT NOT NULL,
    details TEXT NOT NULL,
    PRIMARY KEY (inspection_id, position)
);
CREATE INDEX IF NOT EXISTS issues_by_type
    ON inspection_issues (inspection_id, type, position);
CREATE INDEX IF NOT EXISTS inspections_by_date
    ON inspections (created_at DESC, id DESC);
"""


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open a connection that commits on success and rolls back on error."""
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db
    finally:
        db.close()


def create_app(db_path: str | Path | None = None) -> FastAPI:
    path = Path(db_path or os.getenv("DATASET_DB", "dataset_inspections.sqlite3"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path.parent.mkdir(parents=True, exist_ok=True)
        with connect(path) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
        yield

    app = FastAPI(
        title="Python Data Processing System",
        version="2.0.0",
        description="Upload a table to find exact duplicate rows and missing cells. "
                    "Only the findings and summary counts are stored.",
        lifespan=lifespan,
    )

    def load_inspection(db: sqlite3.Connection, inspection_id: str) -> dict:
        row = db.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Inspection not found.")
        return dict(row)

    @app.get("/")
    def index():
        return {
            "service": "Python Data Processing System",
            "docs": "/docs",
            "upload": "POST /inspections",
            "history": "/inspections",
        }

    @app.get("/health")
    def health():
        with connect(path) as db:
            db.execute("SELECT id FROM inspections LIMIT 1")
        return {"status": "ok"}

    @app.post("/inspections", status_code=201)
    def upload(file: UploadFile = File(...)):
        """Inspect an uploaded CSV, XLSX or XLSM file and store the report."""
        # Some clients send a full Windows path; keep only the file name.
        filename = PureWindowsPath(file.filename or "").name
        if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            raise HTTPException(415, "Upload a CSV, XLSX, or XLSM file.")

        content = file.file.read(MAX_FILE_BYTES + 1)  # one extra byte tells us it is too large
        if len(content) > MAX_FILE_BYTES:
            raise HTTPException(413, "File exceeds 10 MiB.")

        try:
            report, issues = inspect_tables(filename, content)
        except InvalidDataset as error:
            raise HTTPException(422, str(error)) from error

        inspection = {
            "id": uuid4().hex,
            "filename": filename,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "report": report,
        }

        # The report and all issues are written in a single transaction.
        with connect(path) as db:
            db.execute(
                "INSERT INTO inspections (id, filename, created_at, report) VALUES (?, ?, ?, ?)",
                (inspection["id"], filename, inspection["created_at"], json.dumps(report)),
            )
            db.executemany(
                "INSERT INTO inspection_issues (inspection_id, position, type, details) VALUES (?, ?, ?, ?)",
                [
                    (inspection["id"], position, issue["type"], json.dumps(issue))
                    for position, issue in enumerate(issues)
                ],
            )

        return JSONResponse(
            inspection,
            status_code=201,
            headers={"Location": f"/inspections/{inspection['id']}"},
        )

    @app.get("/inspections")
    def history(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=MAX_OFFSET)):
        """Saved inspections, newest first."""
        with connect(path) as db:
            rows = db.execute(
                "SELECT id, filename, created_at FROM inspections "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}

    @app.get("/inspections/{inspection_id}")
    def detail(inspection_id: str):
        with connect(path) as db:
            item = load_inspection(db, inspection_id)
        item["report"] = json.loads(item["report"])
        return item

    @app.get("/inspections/{inspection_id}/issues")
    def list_issues(
        inspection_id: str,
        type: Literal["duplicate", "missing_values", "invalid_row_width"] | None = None,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0, le=MAX_OFFSET),
    ):
        """Findings for one inspection, optionally filtered by type."""
        with connect(path) as db:
            load_inspection(db, inspection_id)  # 404 if it does not exist

            where, params = "WHERE inspection_id = ?", [inspection_id]
            if type is not None:
                where += " AND type = ?"
                params.append(type)

            total = db.execute("SELECT COUNT(*) FROM inspection_issues " + where, params).fetchone()[0]
            rows = db.execute(
                "SELECT details FROM inspection_issues " + where + " ORDER BY position LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()

        return {
            "items": [json.loads(row["details"]) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/inspections/{inspection_id}/report")
    def download_report(inspection_id: str):
        """The summary as a downloadable JSON file."""
        with connect(path) as db:
            item = load_inspection(db, inspection_id)
        return JSONResponse(
            json.loads(item["report"]),
            headers={"Content-Disposition": f'attachment; filename="inspection-{item["id"]}.json"'},
        )

    return app


app = create_app()
