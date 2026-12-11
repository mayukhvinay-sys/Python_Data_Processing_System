"""Step 2: clean and validate one row at a time.

Rule of thumb:
  * Cosmetic problems are FIXED automatically and logged as 'cleaned' (severity info).
  * Missing optional values are kept as NULL and logged as 'missing_value' (severity warning).
  * Missing/invalid required values REJECT the row, logged as error.
"""
import re
import warnings
from datetime import date

import pandas as pd

from app import config
from app.services.ingest import REQUIRED_COLUMNS

NULL_TOKENS = {"", "nan", "null", "none", "n/a", "na", "-", "--", "#n/a", "nil"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_text(value) -> str | None:
    """Collapse whitespace; map null-like tokens to None."""
    if value is None:
        return None
    s = re.sub(r"\s+", " ", str(value)).strip()
    return None if s.lower() in NULL_TOKENS else s


def clean_row(raw: dict, row_number: int) -> tuple[dict | None, list[dict]]:
    """Return (clean_record_or_None, issues). None means the row was rejected."""
    issues: list[dict] = []
    out: dict = {}

    def add(field, itype, severity, message, original=None):
        issues.append({"source_row": row_number, "field": field, "issue_type": itype, "severity": severity,
                       "message": message, "original_value": None if original is None else str(original)})

    def cleaned(field, original, new):
        if original is not None and str(original) != str(new):
            add(field, "cleaned", "info", f"Normalised '{original}' -> '{new}'", original)

    def missing(field, required):
        if required:
            add(field, "missing_value", "error", f"Required field '{field}' is missing")
        else:
            add(field, "missing_value", "warning", f"Optional field '{field}' is missing")

    # ---- order_id -------------------------------------------------------------------------------
    rv = raw.get("order_id"); s = clean_text(rv)
    if s is None:
        missing("order_id", True)
    else:
        out["order_id"] = s.replace(" ", "").upper()
        cleaned("order_id", rv, out["order_id"])

    # ---- customer_name --------------------------------------------------------------------------
    rv = raw.get("customer_name"); s = clean_text(rv)
    if s is None:
        missing("customer_name", True)
    else:
        out["customer_name"] = s.title()
        cleaned("customer_name", rv, out["customer_name"])

    # ---- email ----------------------------------------------------------------------------------
    rv = raw.get("email"); s = clean_text(rv)
    if s is None:
        missing("email", True)
    else:
        e = s.lower().replace(" ", "")
        if EMAIL_RE.match(e):
            out["email"] = e
            cleaned("email", rv, e)
        else:
            add("email", "invalid_value", "error", f"'{s}' is not a valid email address", rv)

    # ---- product --------------------------------------------------------------------------------
    rv = raw.get("product"); s = clean_text(rv)
    if s is None:
        missing("product", True)
    else:
        out["product"] = s
        cleaned("product", rv, s)

    # ---- category / region (optional, title-cased) ---------------------------------------------
    for f in ("category", "region"):
        rv = raw.get(f); s = clean_text(rv)
        if s is None:
            missing(f, False)
            out[f] = None
        else:
            out[f] = s.title()
            cleaned(f, rv, out[f])

    # ---- quantity -------------------------------------------------------------------------------
    rv = raw.get("quantity"); s = clean_text(rv)
    if s is None:
        missing("quantity", True)
    else:
        try:
            num = float(s.replace(",", ""))
            if not num.is_integer():
                raise ValueError("fractional")
            q = int(num)
            if q <= 0:
                add("quantity", "invalid_value", "error", f"Quantity must be > 0 (got {q})", rv)
            elif q > config.MAX_QUANTITY:
                add("quantity", "invalid_value", "error", f"Quantity {q} exceeds limit {config.MAX_QUANTITY}", rv)
            else:
                out["quantity"] = q
                cleaned("quantity", rv, q)
        except ValueError:
            add("quantity", "invalid_value", "error", f"'{s}' is not a whole number", rv)

    # ---- unit_price (strips currency symbols and thousands separators) -------------------------
    rv = raw.get("unit_price"); s = clean_text(rv)
    if s is None:
        missing("unit_price", True)
    else:
        stripped = re.sub(r"[^\d.\-]", "", s.replace(",", ""))
        try:
            p = round(float(stripped), 2)
            if p < 0:
                add("unit_price", "invalid_value", "error", f"Unit price cannot be negative ({p})", rv)
            elif p > config.MAX_UNIT_PRICE:
                add("unit_price", "invalid_value", "error", f"Unit price {p} exceeds limit", rv)
            else:
                out["unit_price"] = p
                cleaned("unit_price", rv, p)
        except ValueError:
            add("unit_price", "invalid_value", "error", f"'{s}' is not a valid price", rv)

    # ---- order_date -----------------------------------------------------------------------------
    rv = raw.get("order_date"); s = clean_text(rv)
    if s is None:
        missing("order_date", True)
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ts = pd.to_datetime(s, errors="coerce")
        if pd.isna(ts):
            add("order_date", "invalid_value", "error", f"'{s}' is not a recognisable date", rv)
        else:
            d: date = ts.date()
            if d > date.today():
                add("order_date", "invalid_value", "error", f"Order date {d} is in the future", rv)
            elif d.year < config.MIN_ORDER_YEAR:
                add("order_date", "invalid_value", "error", f"Order date {d} is before {config.MIN_ORDER_YEAR}", rv)
            else:
                out["order_date"] = d
                cleaned("order_date", rv, d.isoformat())

    # ---- decide ---------------------------------------------------------------------------------
    if any(i["severity"] == "error" for i in issues) or not all(c in out for c in REQUIRED_COLUMNS):
        return None, issues
    out["total_amount"] = round(out["quantity"] * out["unit_price"], 2)  # derived, never trusted from file
    return out, issues
