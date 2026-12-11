"""FastAPI application: upload endpoint, data retrieval, quality checks, analytics and report exports."""
import io
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.database import Base, engine, get_db
from app.models import Issue, Record, Upload
from app.schemas import IssueOut, Page, RecordOut, UploadOut
from app.services import analytics, ingest, pipeline, quality


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)   # create tables on first start
    yield


app = FastAPI(title="Data Processing System", version="1.0.0",
              description="Upload CSV/Excel sales data, clean and validate it, find duplicates and gaps, "
                          "and retrieve analytics through an API.", lifespan=lifespan)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).with_name("dashboard.html"), media_type="text/html")


@app.get("/sample.csv", include_in_schema=False)
def sample_csv():
    path = Path(__file__).resolve().parents[1] / "sample_data" / "sample_orders.csv"
    return FileResponse(path, media_type="text/csv", filename=path.name)


def _get_upload_or_404(db: Session, upload_id: int) -> Upload:
    up = db.get(Upload, upload_id)
    if not up:
        raise HTTPException(404, f"Upload {upload_id} not found")
    return up


def _file_response(df: pd.DataFrame, fmt: str, name: str) -> Response:
    if fmt == "csv":
        return Response(df.to_csv(index=False), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


# ----------------------------------------------------------------------------------------- health
@app.get("/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok"}


# ---------------------------------------------------------------------------------------- uploads
@app.post("/uploads", response_model=UploadOut, status_code=201, tags=["uploads"])
async def upload_file(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Accepts .csv / .xlsx / .xlsm, processes it immediately and returns the processing summary."""
    content = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File larger than {config.MAX_UPLOAD_MB} MB")
    try:
        return pipeline.process_upload(db, file.filename or "", content)
    except ingest.IngestError as e:
        raise HTTPException(422, str(e))


@app.get("/uploads", response_model=list[UploadOut], tags=["uploads"])
def list_uploads(db: Session = Depends(get_db)):
    return db.scalars(select(Upload).order_by(Upload.id.desc())).all()


@app.get("/uploads/{upload_id}", response_model=UploadOut, tags=["uploads"])
def get_upload(upload_id: int, db: Session = Depends(get_db)):
    return _get_upload_or_404(db, upload_id)


@app.delete("/uploads/{upload_id}", tags=["uploads"])
def delete_upload(upload_id: int, db: Session = Depends(get_db)):
    """Removes the upload together with its records and issues (so the file can be re-uploaded)."""
    db.delete(_get_upload_or_404(db, upload_id))
    db.commit()
    return {"deleted": upload_id}


@app.get("/uploads/{upload_id}/issues", response_model=Page, tags=["uploads"])
def upload_issues(upload_id: int, issue_type: str | None = None, severity: str | None = None,
                  page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
                  db: Session = Depends(get_db)):
    _get_upload_or_404(db, upload_id)
    q = select(Issue).where(Issue.upload_id == upload_id)
    if issue_type:
        q = q.where(Issue.issue_type == issue_type)
    if severity:
        q = q.where(Issue.severity == severity)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Issue.source_row, Issue.id).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(total=total, page=page, page_size=page_size, items=[IssueOut.model_validate(r) for r in rows])


# ---------------------------------------------------------------------------------------- records
@app.get("/records", response_model=Page, tags=["records"])
def list_records(category: str | None = None, region: str | None = None, email: str | None = None,
                 product: str | None = None, upload_id: int | None = None,
                 date_from: date | None = None, date_to: date | None = None,
                 min_total: float | None = None, max_total: float | None = None,
                 search: str | None = Query(None, description="matches order id, customer or product"),
                 sort_by: str = Query("order_date", pattern="^(order_date|total_amount|order_id|quantity|unit_price)$"),
                 order: str = Query("desc", pattern="^(asc|desc)$"),
                 page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
                 db: Session = Depends(get_db)):
    q = select(Record)
    if category: q = q.where(func.lower(Record.category) == category.lower())
    if region: q = q.where(func.lower(Record.region) == region.lower())
    if email: q = q.where(Record.email == email.lower())
    if product: q = q.where(func.lower(Record.product) == product.lower())
    if upload_id is not None: q = q.where(Record.upload_id == upload_id)
    if date_from: q = q.where(Record.order_date >= date_from)
    if date_to: q = q.where(Record.order_date <= date_to)
    if min_total is not None: q = q.where(Record.total_amount >= min_total)
    if max_total is not None: q = q.where(Record.total_amount <= max_total)
    if search:
        like = f"%{search.lower()}%"
        q = q.where(func.lower(Record.order_id).like(like) | func.lower(Record.customer_name).like(like)
                    | func.lower(Record.product).like(like))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    col = getattr(Record, sort_by)
    q = q.order_by(col.desc() if order == "desc" else col.asc(), Record.id)
    rows = db.scalars(q.offset((page - 1) * page_size).limit(page_size)).all()
    return Page(total=total, page=page, page_size=page_size, items=[RecordOut.model_validate(r) for r in rows])


@app.get("/records/{order_id}", response_model=RecordOut, tags=["records"])
def get_record(order_id: str, db: Session = Depends(get_db)):
    rec = db.scalar(select(Record).where(Record.order_id == order_id.upper()))
    if not rec:
        raise HTTPException(404, f"Order '{order_id}' not found")
    return rec


# ---------------------------------------------------------------------------------------- quality
@app.get("/quality/duplicates", tags=["quality"])
def duplicates(db: Session = Depends(get_db)):
    """Skipped exact-id duplicates (from the issue log) + possible duplicates among stored records."""
    skipped = db.scalars(select(Issue).where(Issue.issue_type == "duplicate").order_by(Issue.id)).all()
    return {"skipped_duplicates": [IssueOut.model_validate(i) for i in skipped],
            "skipped_duplicate_count": len(skipped), **quality.duplicate_report(db)}


@app.get("/quality/missing", tags=["quality"])
def missing(upload_id: int | None = None, db: Session = Depends(get_db)):
    """Missing values: rejected rows with missing required fields, plus NULL optional columns in stored data."""
    q = select(Issue).where(Issue.issue_type == "missing_value")
    if upload_id is not None:
        q = q.where(Issue.upload_id == upload_id)
    issues = db.scalars(q.order_by(Issue.upload_id, Issue.source_row)).all()
    by_field: dict[str, int] = {}
    for i in issues:
        by_field[f"{i.field}:{i.severity}"] = by_field.get(f"{i.field}:{i.severity}", 0) + 1
    return {"stored_records": quality.missing_value_report(db, upload_id), "issue_counts_by_field": by_field,
            "issues": [IssueOut.model_validate(i) for i in issues]}


@app.get("/quality/gaps", tags=["quality"])
def gaps(upload_id: int | None = None, db: Session = Depends(get_db)):
    """Missing records: ids absent from numeric sequences such as ORD-1001..ORD-1050."""
    q = select(Record.order_id)
    if upload_id is not None:
        q = q.where(Record.upload_id == upload_id)
    return {"gaps": quality.find_sequence_gaps(db.scalars(q).all())}


# -------------------------------------------------------------------------------------- analytics
@app.get("/analytics/summary", tags=["analytics"])
def analytics_summary(upload_id: int | None = None, db: Session = Depends(get_db)):
    return analytics.summary(analytics.load_records_df(db, upload_id))


@app.get("/analytics/by-category", tags=["analytics"])
def by_category(db: Session = Depends(get_db)):
    return analytics.group_by(analytics.load_records_df(db), "category")


@app.get("/analytics/by-region", tags=["analytics"])
def by_region(db: Session = Depends(get_db)):
    return analytics.group_by(analytics.load_records_df(db), "region")


@app.get("/analytics/monthly", tags=["analytics"])
def monthly(db: Session = Depends(get_db)):
    return analytics.monthly(analytics.load_records_df(db))


@app.get("/analytics/top-customers", tags=["analytics"])
def top_customers(limit: int = Query(10, ge=1, le=100), db: Session = Depends(get_db)):
    return analytics.top(analytics.load_records_df(db), "email", limit, "customer_email")


@app.get("/analytics/top-products", tags=["analytics"])
def top_products(limit: int = Query(10, ge=1, le=100), db: Session = Depends(get_db)):
    return analytics.top(analytics.load_records_df(db), "product", limit)


# ---------------------------------------------------------------------------------------- reports
@app.get("/reports/summary", tags=["reports"])
def report_summary(db: Session = Depends(get_db)):
    """One-call JSON report: totals, breakdowns, trend, top lists and data-quality findings."""
    return analytics.full_report(db)


@app.get("/reports/uploads/{upload_id}", tags=["reports"])
def report_for_upload(upload_id: int, db: Session = Depends(get_db)):
    up = _get_upload_or_404(db, upload_id)
    return {"upload": UploadOut.model_validate(up), "report": analytics.full_report(db, upload_id)}


@app.get("/reports/export/summary.xlsx", tags=["reports"])
def export_summary_workbook(db: Session = Depends(get_db)):
    issues = pd.DataFrame([IssueOut.model_validate(i).model_dump() for i in db.scalars(select(Issue)).all()])
    data = analytics.report_to_excel(analytics.full_report(db), issues if not issues.empty else None)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="summary_report.xlsx"'})


@app.get("/reports/export/records", tags=["reports"])
def export_records(fmt: str = Query("csv", pattern="^(csv|xlsx)$"), db: Session = Depends(get_db)):
    return _file_response(analytics.load_records_df(db).drop(columns=["id", "upload_id"], errors="ignore"),
                          fmt, "clean_records")


@app.get("/reports/export/issues", tags=["reports"])
def export_issues(fmt: str = Query("csv", pattern="^(csv|xlsx)$"), upload_id: int | None = None,
                  db: Session = Depends(get_db)):
    q = select(Issue)
    if upload_id is not None:
        q = q.where(Issue.upload_id == upload_id)
    df = pd.DataFrame([IssueOut.model_validate(i).model_dump() for i in db.scalars(q).all()])
    return _file_response(df, fmt, "issues")
