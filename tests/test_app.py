import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import create_app


def upload(client, name, content):
    return client.post("/inspections", files={"file": (name, content)})


def test_csv_exact_duplicates_and_blanks(tmp_path):
    original = b"id,name,city\n001,Ada,Delhi\n001,Ada,Delhi\n001,ADA,Delhi\n001,Ada ,Delhi\n002,Lee,\n002,Lee,\n003,Jo,NA\n"
    source = tmp_path / "input.csv"
    source.write_bytes(original)
    database = tmp_path / "quality.sqlite3"
    with TestClient(create_app(database)) as client:
        response = upload(client, source.name, source.read_bytes())
        assert response.status_code == 201
        result = response.json()
        assert response.headers["location"] == f"/inspections/{result['id']}"
        assert result["report"]["totals"] == {
            "rows": 7, "duplicate_rows": 2, "rows_with_missing_values": 2,
            "missing_cells": 2, "invalid_rows": 0,
        }
    assert source.read_bytes() == original

    with TestClient(create_app(database)) as client:
        path = f"/inspections/{result['id']}"
        assert client.get("/").json()["docs"] == "/docs"
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/inspections").json()["items"][0]["id"] == result["id"]
        assert client.get(path).json() == result
        page = client.get(path + "/issues?type=duplicate&limit=1&offset=1").json()
        assert page["total"] == 2
        assert page["items"] == [{"table": "CSV", "row_number": 7, "type": "duplicate", "first_row_number": 6}]
        missing = client.get(path + "/issues?type=missing_values").json()
        assert [issue["columns"] for issue in missing["items"]] == [["city"], ["city"]]
        download = client.get(path + "/report")
        assert download.headers["content-disposition"].startswith("attachment;")
        assert download.json() == result["report"]


def test_excel_arbitrary_sheets_and_types(tmp_path):
    book = Workbook()
    first = book.active
    first.title = "Inventory"
    for row in [("Item", "Stock"), ("A", 3), ("A", 3), ("A", "3"), ("B", None)]:
        first.append(row)
    second = book.create_sheet("Survey")
    second.append(["Answer"])
    second.append([True])
    second.append([1])
    book.create_sheet("Empty")
    data = io.BytesIO()
    book.save(data)

    with TestClient(create_app(tmp_path / "quality.sqlite3")) as client:
        response = upload(client, "input.xlsx", data.getvalue())
        assert response.status_code == 201
        report = response.json()["report"]
        assert report["totals"] == {
            "rows": 6, "duplicate_rows": 1, "rows_with_missing_values": 1,
            "missing_cells": 1, "invalid_rows": 0,
        }
        assert [table["table"] for table in report["tables"]] == ["Inventory", "Survey"]


def test_validation_and_row_width(tmp_path):
    with TestClient(create_app(tmp_path / "quality.sqlite3")) as client:
        assert upload(client, "bad.txt", b"hello").status_code == 415
        assert upload(client, "bad.xlsx", b"invalid workbook").status_code == 422
        assert upload(client, "bad.csv", b"x,x\n1,2").status_code == 422
        assert client.get("/inspections/unknown").status_code == 404
        response = upload(client, "sample.csv", b"x,y\n1\n1\n2,3,4\n")
        assert response.status_code == 201
        assert response.json()["report"]["totals"] == {
            "rows": 3, "duplicate_rows": 0, "rows_with_missing_values": 2,
            "missing_cells": 2, "invalid_rows": 3,
        }
