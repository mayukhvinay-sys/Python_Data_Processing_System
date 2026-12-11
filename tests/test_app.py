import io
import os

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.services import cleaning, quality

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "sample_data")


@pytest.fixture()
def client():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.clear()


def up(client, name, data, ctype="text/csv"):
    return client.post("/uploads", files={"file": (name, data, ctype)})


CSV = ("order_id,customer_name,email,product,quantity,unit_price,order_date,category,region\n"
       "ORD-001,anna lee,ANNA@x.com,Pen,2,10,2025-01-05,Stationery,north\n"
       "ORD-002,bob ray,bob@x.com,Pen,1,10,2025-02-05,Stationery,\n"
       "ORD-004,cy dee,cy@x.com,Desk,1,100,2025-02-06,Furniture,south\n")


def test_csv_upload_cleans_and_stores(client):
    r = up(client, "a.csv", CSV)
    assert r.status_code == 201
    body = r.json()
    assert body["rows_received"] == 3 and body["rows_inserted"] == 3 and body["status"] == "completed"
    rec = client.get("/records/ord-001").json()
    assert rec["customer_name"] == "Anna Lee" and rec["email"] == "anna@x.com" and rec["total_amount"] == 20.0


def test_xlsx_upload(client):
    buf = io.BytesIO()
    pd.read_csv(io.StringIO(CSV)).to_excel(buf, index=False)
    r = up(client, "a.xlsx", buf.getvalue())
    assert r.status_code == 201 and r.json()["rows_inserted"] == 3


def test_gap_detection(client):
    up(client, "a.csv", CSV)
    gaps = client.get("/quality/gaps").json()["gaps"]
    assert gaps[0]["missing_ids"] == ["ORD-003"]


def test_missing_optional_flagged(client):
    up(client, "a.csv", CSV)
    m = client.get("/quality/missing").json()
    assert m["stored_records"]["columns"]["region"]["missing"] == 1


def test_duplicate_across_uploads_skipped(client):
    up(client, "a.csv", CSV)
    second = up(client, "b.csv", CSV).json()
    assert second["duplicates_skipped"] == 3 and second["rows_inserted"] == 0
    assert client.get("/records").json()["total"] == 3


def test_row_accounting_invariant_on_messy_sample(client):
    r = up(client, "sample_orders.csv", open(os.path.join(SAMPLE, "sample_orders.csv"), "rb").read()).json()
    assert r["rows_received"] == r["rows_inserted"] + r["rows_rejected"] + r["duplicates_skipped"]
    assert r["duplicates_skipped"] == 2 and r["rows_rejected"] == 5 and r["possible_duplicates"] >= 1
    assert r["status"] == "completed"
    gaps = client.get("/quality/gaps").json()["gaps"]
    assert {"ORD-1010", "ORD-1011", "ORD-1025", "ORD-1040"} <= set(gaps[0]["missing_ids"])


def test_csv_and_xlsx_of_same_data_give_same_result(client):
    a = up(client, "s.csv", open(os.path.join(SAMPLE, "sample_orders.csv"), "rb").read()).json()
    client.delete(f"/uploads/{a['id']}")
    b = up(client, "s.xlsx", open(os.path.join(SAMPLE, "sample_orders.xlsx"), "rb").read()).json()
    for k in ("rows_received", "rows_inserted", "rows_rejected", "duplicates_skipped"):
        assert a[k] == b[k]


def test_rejects_bad_files(client):
    assert up(client, "a.txt", "x").status_code == 422
    assert up(client, "a.csv", "").status_code == 422
    assert up(client, "a.csv", "foo,bar\n1,2\n").status_code == 422   # missing required columns
    assert up(client, "a.xlsx", b"not really excel").status_code == 422
    assert client.get("/uploads").json()[0]["status"] == "failed"      # failures are audited


def test_filters_pagination_and_404(client):
    up(client, "a.csv", CSV)
    assert client.get("/records?category=stationery").json()["total"] == 2
    assert client.get("/records?page_size=1&page=2").json()["items"].__len__() == 1
    assert client.get("/records?search=desk").json()["total"] == 1
    assert client.get("/records/NOPE").status_code == 404


def test_reports_and_exports(client):
    up(client, "a.csv", CSV)
    rep = client.get("/reports/summary").json()
    assert rep["summary"]["total_revenue"] == 130.0 and rep["summary"]["unique_customers"] == 3
    assert client.get("/reports/export/records?fmt=csv").text.startswith("order_id")
    x = client.get("/reports/export/summary.xlsx")
    assert pd.ExcelFile(io.BytesIO(x.content)).sheet_names[0] == "Summary"
    assert client.get("/reports/export/issues?fmt=xlsx").status_code == 200


def test_delete_upload_allows_reupload(client):
    uid = up(client, "a.csv", CSV).json()["id"]
    client.delete(f"/uploads/{uid}")
    assert client.get("/records").json()["total"] == 0
    assert up(client, "a.csv", CSV).json()["rows_inserted"] == 3


@pytest.mark.parametrize("field,val", [("quantity", "0"), ("unit_price", "abc"), ("order_date", "garbage"),
                                       ("email", "a@b"), ("unit_price", "-5")])
def test_validation_unit(field, val):
    raw = dict(order_id="O1", customer_name="a", email="a@b.com", product="p", quantity="1",
               unit_price="1", order_date="2025-01-01")
    raw[field] = val
    rec, issues = cleaning.clean_row(raw, 2)
    assert rec is None and any(i["field"] == field and i["severity"] == "error" for i in issues)


def test_gap_zero_padding():
    g = quality.find_sequence_gaps(["A-001", "A-004"])
    assert g[0]["missing_ids"] == ["A-002", "A-003"]


def test_far_apart_id_series_are_not_one_giant_gap():
    g = quality.find_sequence_gaps(["ORD-1001", "ORD-1003", "ORD-2001", "ORD-2002"])
    assert len(g) == 1 and g[0]["missing_ids"] == ["ORD-1002"]

def test_dashboard_sample_workflow(client):
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Try sample data" in dashboard.text
    sample = client.get("/sample.csv")
    assert sample.status_code == 200
    uploaded = up(client, "sample_orders.csv", sample.content)
    assert uploaded.status_code == 201
    metrics = uploaded.json()
    assert (metrics["rows_received"], metrics["rows_inserted"], metrics["rows_rejected"]) == (66, 59, 5)
    assert metrics["duplicates_skipped"] == 2
    upload_id = metrics["id"]
    report = client.get(f"/reports/uploads/{upload_id}").json()["report"]
    assert report["summary"]["total_records"] == 59
    assert "ORD-1010" in report["data_quality"]["sequence_gaps"][0]["missing_ids"]
    assert client.get(f"/records?upload_id={upload_id}&page_size=10").json()["total"] == 59
    assert client.get(f"/uploads/{upload_id}/issues?severity=error").json()["total"] >= 5
    assert client.get(f"/reports/export/issues?fmt=csv&upload_id={upload_id}").status_code == 200
