"""Duplicate, missing-value and missing-sequence detection."""
import re
from collections import defaultdict

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.models import Record

CHUNK = 500
_ID_RE = re.compile(r"^(.*?)(\d+)$")


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def existing_order_ids(db: Session, order_ids) -> set[str]:
    found: set[str] = set()
    for chunk in _chunks(set(order_ids)):
        found.update(db.scalars(select(Record.order_id).where(Record.order_id.in_(chunk))))
    return found


def existing_signatures(db: Session, emails) -> dict[tuple, str]:
    """Content signature -> order_id for stored records belonging to the given emails."""
    sigs: dict[tuple, str] = {}
    for chunk in _chunks(set(emails)):
        rows = db.execute(select(Record.email, Record.product, Record.order_date, Record.quantity,
                                 Record.unit_price, Record.order_id).where(Record.email.in_(chunk)))
        for e, p, d, q, u, oid in rows:
            sigs.setdefault((e, p, d, q, u), oid)
    return sigs


def signature(rec: dict) -> tuple:
    return (rec["email"], rec["product"], rec["order_date"], rec["quantity"], rec["unit_price"])


def find_sequence_gaps(order_ids, limit: int = 1000, max_span: int | None = None) -> list[dict]:
    """Find missing IDs inside numeric series such as ORD-1001 ... ORD-1050.
    IDs are grouped by prefix, then split into separate series wherever two neighbouring numbers are more than
    `max_span` apart (so ORD-1060 and ORD-2001 are two series, not 940 'missing' records).
    Zero padding is preserved when reconstructing missing ids."""
    max_span = config.MAX_GAP_SPAN if max_span is None else max_span
    groups: dict[str, dict[int, int]] = defaultdict(dict)  # prefix -> {number: width}
    for oid in order_ids:
        m = _ID_RE.match(oid)
        if m:
            groups[m.group(1)][int(m.group(2))] = len(m.group(2))
    gaps = []
    for prefix, nums in sorted(groups.items()):
        ordered = sorted(nums)
        series, cur = [], [ordered[0]]
        for n in ordered[1:]:
            if n - cur[-1] - 1 > max_span:
                series.append(cur); cur = [n]
            else:
                cur.append(n)
        series.append(cur)
        for ser in series:
            if len(ser) < 2:
                continue
            lo, hi, present = ser[0], ser[-1], set(ser)
            width = max(nums[n] for n in ser)
            missing = [n for n in range(lo, hi + 1) if n not in present]
            if missing:
                gaps.append({
                    "prefix": prefix, "range_start": f"{prefix}{str(lo).zfill(width)}",
                    "range_end": f"{prefix}{str(hi).zfill(width)}", "missing_count": len(missing),
                    "missing_ids": [f"{prefix}{str(n).zfill(width)}" for n in missing[:limit]],
                    "truncated": len(missing) > limit,
                })
    return gaps


def missing_value_report(db: Session, upload_id: int | None = None) -> dict:
    """NULL counts per optional column in stored records (required columns can never be NULL by design)."""
    cols = ["category", "region"]
    q = select(func.count(Record.id), *[func.count(Record.id) - func.count(getattr(Record, c)) for c in cols])
    if upload_id is not None:
        q = q.where(Record.upload_id == upload_id)
    total, *nulls = db.execute(q).one()
    return {
        "total_records": total,
        "columns": {c: {"missing": int(n or 0), "pct": round(100 * (n or 0) / total, 2) if total else 0.0}
                    for c, n in zip(cols, nulls)},
    }


def duplicate_report(db: Session) -> dict:
    """Possible duplicates among STORED records: same customer+product+date+qty+price but different order_id.
    (Identical order_ids can't coexist in the table: the UNIQUE constraint + pipeline reject them.)"""
    rows = db.execute(select(Record.order_id, Record.email, Record.product, Record.order_date,
                             Record.quantity, Record.unit_price)).all()
    df = pd.DataFrame(rows, columns=["order_id", "email", "product", "order_date", "quantity", "unit_price"])
    groups = []
    if not df.empty:
        key = ["email", "product", "order_date", "quantity", "unit_price"]
        dup = df[df.duplicated(subset=key, keep=False)]
        for k, g in dup.groupby(key):
            e, p, d, q, u = k
            groups.append({"email": e, "product": p, "order_date": d.isoformat(), "quantity": int(q),
                           "unit_price": float(u), "count": len(g), "order_ids": sorted(g["order_id"])})
    return {"possible_duplicate_groups": len(groups), "groups": groups}
