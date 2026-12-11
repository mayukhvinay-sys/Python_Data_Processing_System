"""Creates deliberately messy sample files: sample_orders.csv and sample_orders.xlsx."""
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

random.seed(7)
OUT = Path(__file__).resolve().parent.parent / "sample_data"
OUT.mkdir(exist_ok=True)

products = {"Laptop": ("Electronics", 55000), "Mouse": ("Electronics", 600), "Desk": ("Furniture", 9000),
            "Chair": ("Furniture", 6500), "Notebook": ("Stationery", 80), "Pen Pack": ("Stationery", 120)}
people = [("asha rao", "asha@example.com"), ("ravi kumar", "ravi@example.com"),
          ("MEERA  NAIR", "Meera@Example.com"), ("john doe", "john@example.com"), ("li wei", "li@example.com")]
regions = ["north", "SOUTH", "East", "west", None]

rows = []
for n in range(1001, 1061):
    if n in (1010, 1011, 1025, 1040):      # 4 deliberately missing records (gaps in the sequence)
        continue
    name, email = random.choice(people)
    prod = random.choice(list(products))
    cat, price = products[prod]
    d = date(2025, 1, 1) + timedelta(days=random.randint(0, 300))
    rows.append({"Order ID": f"ord-{n}", "Customer": name, "Email": email, "Product": prod, "Category": cat,
                 "Qty": random.randint(1, 5), "Price": f"{price:,}", "Date": d.strftime("%d-%b-%Y"),
                 "Region": random.choice(regions)})

# messy / bad rows
rows.append({**rows[0]})                                                         # exact duplicate row
rows.append({**rows[1], "Order ID": "ORD-1002", "Qty": 9})                       # conflicting duplicate id
rows.append({**rows[2], "Order ID": "ORD-2001"})                                 # possible duplicate (new id)
rows.append({**rows[3], "Order ID": "ORD-2002", "Email": "not-an-email"})        # invalid email
rows.append({**rows[4], "Order ID": "ORD-2003", "Qty": "-3"})                    # negative quantity
rows.append({**rows[5], "Order ID": "ORD-2004", "Date": "2999-01-01"})           # future date
rows.append({**rows[6], "Order ID": "ORD-2005", "Customer": ""})                 # missing required name
rows.append({**rows[7], "Order ID": "", })                                       # missing order id
rows.append({**rows[8], "Order ID": "ORD-2006", "Price": "$1,250.50", "Qty": "2.0"})  # currency + float qty (cleanable)
rows.append({**rows[9], "Order ID": "ORD-2007", "Region": "N/A", "Category": ""})     # missing optional fields

df = pd.DataFrame(rows)
df.to_csv(OUT / "sample_orders.csv", index=False)
df.to_excel(OUT / "sample_orders.xlsx", index=False)
print(f"Wrote {len(df)} rows to {OUT}")
