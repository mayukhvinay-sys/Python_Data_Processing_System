"""Step 1: turn raw uploaded bytes into a DataFrame with canonical column names."""
import io
import os
import re

import pandas as pd

from app.config import ALLOWED_EXTENSIONS

REQUIRED_COLUMNS = ["order_id", "customer_name", "email", "product", "quantity", "unit_price", "order_date"]
OPTIONAL_COLUMNS = ["category", "region"]
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

# Different spreadsheets call the same thing by different names; map them to one canonical name.
COLUMN_ALIASES = {
    "id": "order_id", "orderid": "order_id", "order_no": "order_id", "order_number": "order_id",
    "customer": "customer_name", "name": "customer_name", "client": "customer_name",
    "client_name": "customer_name", "customername": "customer_name",
    "email_address": "email", "e_mail": "email", "mail": "email", "customer_email": "email",
    "item": "product", "product_name": "product", "item_name": "product",
    "qty": "quantity", "units": "quantity", "quantity_sold": "quantity",
    "price": "unit_price", "unitprice": "unit_price", "price_per_unit": "unit_price", "rate": "unit_price",
    "date": "order_date", "orderdate": "order_date", "purchase_date": "order_date",
    "cat": "category", "product_category": "category",
    "area": "region", "zone": "region", "territory": "region",
}


class IngestError(ValueError):
    """Raised for problems with the file as a whole (wrong type, unreadable, missing columns)."""


def get_extension(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise IngestError(f"Unsupported file type '{ext or 'none'}'. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")
    return ext


def normalize_column_name(name: object) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", str(name).strip().lower()).strip("_")
    return COLUMN_ALIASES.get(s, s)


def read_file(filename: str, content: bytes) -> pd.DataFrame:
    """Read CSV/XLSX as *strings* (dtype=str) so pandas never guesses types and silently corrupts data
    (e.g. turning 'ORD-001' fine but '00123' into 123, or an empty cell into NaN float)."""
    ext = get_extension(filename)
    if not content:
        raise IngestError("The uploaded file is empty.")
    try:
        if ext == ".csv":
            try:
                df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False,
                                 encoding="utf-8-sig", skipinitialspace=True)
            except UnicodeDecodeError:
                df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False,
                                 encoding="latin-1", skipinitialspace=True)
        else:
            df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False, engine="openpyxl")
    except pd.errors.EmptyDataError as e:
        raise IngestError("The file contains no data.") from e
    except Exception as e:  # corrupt zip, bad csv quoting, etc.
        raise IngestError(f"Could not parse the file: {e}") from e

    df.columns = [normalize_column_name(c) for c in df.columns]
    if df.columns.duplicated().any():
        dupes = sorted(set(df.columns[df.columns.duplicated()]))
        raise IngestError(f"Duplicate column names after normalisation: {dupes}")

    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise IngestError(f"Missing required column(s): {missing}. Found: {list(df.columns)}")

    # Remember the original spreadsheet row (header is row 1, first data row is row 2).
    df["_source_row"] = df.index + 2
    # Drop rows where every real column is blank (common trailing empty rows in Excel).
    data_cols = [c for c in df.columns if c != "_source_row"]
    blank = df[data_cols].apply(lambda col: col.astype(str).str.strip() == "").all(axis=1)
    df = df.loc[~blank].reset_index(drop=True)
    if df.empty:
        raise IngestError("The file has headers but no data rows.")
    return df
