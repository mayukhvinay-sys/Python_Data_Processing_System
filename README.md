# Data Processing System
FastAPI + SQLAlchemy + pandas. Upload CSV/Excel -> clean & validate -> detect duplicates/missing -> query APIs & reports.

    pip install -r requirements.txt
    python scripts/generate_sample_data.py      # messy sample CSV/XLSX
    uvicorn app.main:app --reload                # interactive docs at http://127.0.0.1:8000/docs
    pytest -q                                    # 18 tests

Env vars: DATABASE_URL (default sqlite:///./data_processing.db), MAX_UPLOAD_MB (10), MAX_GAP_SPAN (50).
Required columns: order_id, customer_name, email, product, quantity, unit_price, order_date. Optional: category, region.
Common header aliases (Qty, Price, Date, Customer ...) are mapped automatically.
