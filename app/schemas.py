"""Pydantic response models (what the API returns)."""
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UploadOut(ORM):
    id: int
    filename: str
    file_type: str
    uploaded_at: datetime
    status: str
    error_message: str | None
    rows_received: int
    rows_inserted: int
    rows_rejected: int
    duplicates_skipped: int
    possible_duplicates: int
    cleaned_values: int


class RecordOut(ORM):
    id: int
    upload_id: int
    source_row: int
    order_id: str
    customer_name: str
    email: str
    product: str
    category: str | None
    quantity: int
    unit_price: float
    total_amount: float
    order_date: date
    region: str | None


class IssueOut(ORM):
    id: int
    upload_id: int
    source_row: int | None
    field: str | None
    issue_type: str
    severity: str
    message: str
    original_value: str | None
    related_order_id: str | None


class Page(BaseModel):
    total: int
    page: int
    page_size: int
    items: list
