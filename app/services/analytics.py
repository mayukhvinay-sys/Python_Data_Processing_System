"""Aggregations and report building. Uses pandas on top of the DB so it stays database-agnostic."""
import io

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Issue, Record, Upload
from app.services import quality

COLS = ["id", "upload_id", "order_id", "customer_name", "email", "product", "category",
        "quantity", "unit_price", "total_amount", "order_date", "region"]


def load_records_df(db: Session, upload_id: int | None = None) -> pd.DataFrame:
    stmt = select(*[getattr(Record, c) for c in COLS])
    if upload_id is not None:
        stmt = stmt.where(Record.upload_id == upload_id)
    df = pd.DataFrame(db.execute(stmt).all(), columns=COLS)
    if not df.empty:
        df["order_date"] = pd.to_datetime(df["order_date"])
    return df


def _r(x, n=2):
    return round(float(x), n)


def summary(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"total_records": 0, "total_revenue": 0.0, "total_units": 0, "average_order_value": 0.0,
                "median_order_value": 0.0, "unique_customers": 0, "unique_products": 0,
                "date_range": {"start": None, "end": None}}
    return {
        "total_records": int(len(df)),
        "total_revenue": _r(df["total_amount"].sum()),
        "total_units": int(df["quantity"].sum()),
        "average_order_value": _r(df["total_amount"].mean()),
        "median_order_value": _r(df["total_amount"].median()),
        "unique_customers": int(df["email"].nunique()),
        "unique_products": int(df["product"].nunique()),
        "date_range": {"start": df["order_date"].min().date().isoformat(),
                       "end": df["order_date"].max().date().isoformat()},
    }


def group_by(df: pd.DataFrame, col: str) -> list[dict]:
    if df.empty:
        return []
    g = (df.assign(**{col: df[col].fillna("Unspecified")})
           .groupby(col).agg(orders=("id", "count"), units=("quantity", "sum"), revenue=("total_amount", "sum"))
           .sort_values("revenue", ascending=False).reset_index())
    total = g["revenue"].sum()
    g["revenue_share_pct"] = (100 * g["revenue"] / total).round(2) if total else 0.0
    g["revenue"] = g["revenue"].round(2)
    return g.to_dict("records")


def monthly(df: pd.DataFrame) -> list[dict]:
    if df.empty:
        return []
    g = (df.assign(month=df["order_date"].dt.strftime("%Y-%m")).groupby("month")
           .agg(orders=("id", "count"), units=("quantity", "sum"), revenue=("total_amount", "sum"))
           .sort_index().reset_index())
    g["revenue"] = g["revenue"].round(2)
    g["revenue_change_pct"] = (g["revenue"].pct_change() * 100).round(2)
    return g.astype(object).where(g.notna(), None).to_dict("records")


def top(df: pd.DataFrame, col: str, n: int = 10, label: str | None = None) -> list[dict]:
    if df.empty:
        return []
    g = (df.groupby(col).agg(orders=("id", "count"), units=("quantity", "sum"), revenue=("total_amount", "sum"))
           .sort_values("revenue", ascending=False).head(n).reset_index())
    g["revenue"] = g["revenue"].round(2)
    return g.rename(columns={col: label or col}).to_dict("records")


def full_report(db: Session, upload_id: int | None = None) -> dict:
    df = load_records_df(db, upload_id)
    ids = df["order_id"].tolist() if not df.empty else []
    return {
        "summary": summary(df),
        "by_category": group_by(df, "category"),
        "by_region": group_by(df, "region"),
        "monthly_trend": monthly(df),
        "top_customers": top(df, "email", 10, "customer_email"),
        "top_products": top(df, "product", 10),
        "data_quality": {
            "missing_values": quality.missing_value_report(db, upload_id),
            "sequence_gaps": quality.find_sequence_gaps(ids),
            "possible_duplicates": quality.duplicate_report(db) if upload_id is None else None,
            "issue_counts": issue_counts(db, upload_id),
        },
    }


def issue_counts(db: Session, upload_id: int | None = None) -> dict:
    from sqlalchemy import func
    q = select(Issue.issue_type, Issue.severity, func.count(Issue.id)).group_by(Issue.issue_type, Issue.severity)
    if upload_id is not None:
        q = q.where(Issue.upload_id == upload_id)
    return {f"{t}:{s}": n for t, s, n in db.execute(q)}


def report_to_excel(report: dict, issues_df: pd.DataFrame | None = None) -> bytes:
    """Multi-sheet workbook of the full report."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(list(report["summary"].items()), columns=["metric", "value"]).assign(
            value=lambda d: d["value"].astype(str)).to_excel(xw, sheet_name="Summary", index=False)
        for name, key in [("By Category", "by_category"), ("By Region", "by_region"),
                          ("Monthly Trend", "monthly_trend"), ("Top Customers", "top_customers"),
                          ("Top Products", "top_products")]:
            pd.DataFrame(report[key]).to_excel(xw, sheet_name=name, index=False)
        dq = report["data_quality"]
        pd.DataFrame([{"column": c, **v} for c, v in dq["missing_values"]["columns"].items()]).to_excel(
            xw, sheet_name="Missing Values", index=False)
        pd.DataFrame([{**g, "missing_ids": ", ".join(g["missing_ids"])} for g in dq["sequence_gaps"]]).to_excel(
            xw, sheet_name="Sequence Gaps", index=False)
        if dq["possible_duplicates"]:
            pd.DataFrame([{**g, "order_ids": ", ".join(g["order_ids"])}
                          for g in dq["possible_duplicates"]["groups"]]).to_excel(xw, sheet_name="Possible Duplicates", index=False)
        if issues_df is not None:
            issues_df.to_excel(xw, sheet_name="Issues", index=False)
        for ws in xw.book.worksheets:  # readable column widths
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(
                    max(len(str(c.value)) if c.value is not None else 0 for c in col) + 2, 60)
    return buf.getvalue()
