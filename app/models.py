"""ORM tables: uploads (audit log), records (clean data), issues (everything we found/changed)."""
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Upload(Base):
    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    status: Mapped[str] = mapped_column(String(20), default="processing")  # processing|completed|failed
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    rows_received: Mapped[int] = mapped_column(Integer, default=0)
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)       # failed validation
    duplicates_skipped: Mapped[int] = mapped_column(Integer, default=0)  # exact order_id repeats
    possible_duplicates: Mapped[int] = mapped_column(Integer, default=0) # same content, different id (kept, flagged)
    cleaned_values: Mapped[int] = mapped_column(Integer, default=0)      # individual cells auto-corrected

    records: Mapped[list["Record"]] = relationship(back_populates="upload", cascade="all, delete-orphan")
    issues: Mapped[list["Issue"]] = relationship(back_populates="upload", cascade="all, delete-orphan")


class Record(Base):
    __tablename__ = "records"

    id: Mapped[int] = mapped_column(primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"), index=True)
    source_row: Mapped[int] = mapped_column(Integer)  # row number in the original file (header = row 1)

    order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255), index=True)
    product: Mapped[str] = mapped_column(String(255), index=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Float)
    total_amount: Mapped[float] = mapped_column(Float)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    region: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)

    upload: Mapped[Upload] = relationship(back_populates="records")


class Issue(Base):
    __tablename__ = "issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"), index=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # missing_value | invalid_value | duplicate | possible_duplicate | cleaned
    issue_type: Mapped[str] = mapped_column(String(30), index=True)
    severity: Mapped[str] = mapped_column(String(10))  # error | warning | info
    message: Mapped[str] = mapped_column(Text)
    original_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    related_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    upload: Mapped[Upload] = relationship(back_populates="issues")
