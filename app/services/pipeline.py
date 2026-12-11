"""Orchestrates one upload end-to-end: ingest -> clean/validate -> dedupe -> persist -> audit log."""
import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Issue, Record, Upload
from app.services import cleaning, ingest, quality

log = logging.getLogger("pipeline")


def process_upload(db: Session, filename: str, content: bytes) -> Upload:
    ext = ingest.get_extension(filename)          # raises IngestError before anything is stored
    upload = Upload(filename=filename, file_type=ext.lstrip("."), status="processing")
    db.add(upload)
    db.commit()                                    # commit now so even failed uploads leave an audit row

    try:
        df = ingest.read_file(filename, content)
    except ingest.IngestError as e:
        upload.status, upload.error_message = "failed", str(e)
        db.commit()
        raise

    try:
        _run(db, upload, df)
    except Exception as e:
        db.rollback()
        upload = db.get(Upload, upload.id)
        upload.status, upload.error_message = "failed", f"Unexpected error: {e}"
        db.commit()
        log.exception("Upload %s failed", upload.id)
        raise
    return upload


def _run(db: Session, upload: Upload, df) -> None:
    upload.rows_received = len(df)
    issues: list[dict] = []
    good: list[dict] = []

    # ---- 1. clean + validate every row ---------------------------------------------------------
    for raw in df.to_dict("records"):
        row_no = int(raw.pop("_source_row"))
        rec, row_issues = cleaning.clean_row(raw, row_no)
        issues.extend(row_issues)
        if rec is not None:
            rec["source_row"] = row_no
            good.append(rec)
    validation_rejected = upload.rows_received - len(good)

    # ---- 2. duplicates ---------------------------------------------------------------------------
    in_db = quality.existing_order_ids(db, [r["order_id"] for r in good])
    db_sigs = quality.existing_signatures(db, [r["email"] for r in good])
    seen_ids: dict[str, dict] = {}
    seen_sigs: dict[tuple, str] = {}
    to_insert: list[dict] = []
    dup_skipped = possible = 0

    for rec in good:
        oid, row_no = rec["order_id"], rec["source_row"]
        if oid in seen_ids:
            first = seen_ids[oid]
            same = all(first[k] == rec[k] for k in ("email", "product", "quantity", "unit_price", "order_date"))
            kind = "identical" if same else "conflicting"
            issues.append(_issue(row_no, "order_id", "duplicate", "error",
                                 f"Duplicate order_id '{oid}' in this file ({kind} to row {first['source_row']}); skipped",
                                 oid, oid))
            dup_skipped += 1
            continue
        if oid in in_db:
            issues.append(_issue(row_no, "order_id", "duplicate", "error",
                                 f"order_id '{oid}' already exists in the database; skipped", oid, oid))
            dup_skipped += 1
            continue
        seen_ids[oid] = rec
        sig = quality.signature(rec)
        other = seen_sigs.get(sig) or db_sigs.get(sig)
        if other:
            issues.append(_issue(row_no, None, "possible_duplicate", "warning",
                                 f"Same customer/product/date/qty/price as order '{other}' but different id; kept, please review",
                                 None, other))
            possible += 1
        seen_sigs.setdefault(sig, oid)
        to_insert.append(rec)

    # ---- 3. persist (single transaction) ---------------------------------------------------------
    try:
        db.add_all(Record(upload_id=upload.id, **r) for r in to_insert)
        db.flush()
    except IntegrityError:
        # Another request inserted the same order_id between our check and insert (race). Retry safely, row by row.
        db.rollback()
        to_insert, extra = _insert_individually(db, upload.id, to_insert)
        dup_skipped += extra

    db.add_all(Issue(upload_id=upload.id, **i) for i in issues)

    upload = db.merge(upload)
    upload.rows_inserted = len(to_insert)
    upload.rows_rejected = validation_rejected
    upload.duplicates_skipped = dup_skipped
    upload.possible_duplicates = possible
    upload.cleaned_values = sum(1 for i in issues if i["issue_type"] == "cleaned")
    upload.status = "completed"
    db.commit()


def _insert_individually(db: Session, upload_id: int, rows: list[dict]) -> tuple[list[dict], int]:
    ok, skipped = [], 0
    for r in rows:
        try:
            with db.begin_nested():
                db.add(Record(upload_id=upload_id, **r))
            ok.append(r)
        except IntegrityError:
            skipped += 1
    return ok, skipped


def _issue(row, field, itype, sev, msg, original, related) -> dict:
    return {"source_row": row, "field": field, "issue_type": itype, "severity": sev, "message": msg,
            "original_value": original, "related_order_id": related}
