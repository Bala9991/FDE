# FastAPI CSV APIs

This repository contains two independent FastAPI applications. Each app reads and writes its own CSV file in the same directory as `main.py`; request and response bodies use JSON.

## Setup

From the repository root, install the shared dependencies:

```powershell
python -m pip install -r requirements.txt
```

Run one app at a time from its directory:

```powershell
cd activity_1
uvicorn main:app --reload
```

```powershell
cd activity_2
uvicorn main:app --reload
```

Both apps use port 8000 by default. Open `http://127.0.0.1:8000/docs` for the interactive Swagger UI. Set a different `--port` if both apps need to run simultaneously.

## Activity 1: Course enrollments

File: [`activity_1/enrollments.csv`](activity_1/enrollments.csv)

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/enrollments` | List and filter using `course`, `status`, and `search` |
| GET | `/enrollments/{enrollment_id}` | Get an enrollment |
| POST | `/enrollments` | Create an Active enrollment |
| PUT | `/enrollments/{enrollment_id}` | Replace all editable fields |
| PATCH | `/enrollments/{enrollment_id}` | Update only supplied fields |
| DELETE | `/enrollments/{enrollment_id}` | Permanently remove an enrollment |

Emails are compared case-insensitively; course fee limits, full-payment completion, and the cancelled-status transition rule are enforced.

## Activity 2: Inventory

File: [`activity_2/inventory.csv`](activity_2/inventory.csv)

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/products` | List/filter by `category` and `low_stock` |
| GET | `/products/{product_id}` | Get a product |
| POST | `/products` | Create a product |
| PUT | `/products/{product_id}` | Replace all editable product fields |
| PATCH | `/products/{product_id}` | Update only supplied fields |
| DELETE | `/products/{product_id}` | Delete only when quantity is zero |
| POST | `/products/{product_id}/sell` | Sell units if sufficient stock exists |
| POST | `/products/{product_id}/restock` | Add units to existing stock |

Product names are unique case-insensitively. Prices are positive with at most two decimal places. Low stock means `quantity <= reorder_level`.

## CSV design and limitation

Each app creates its CSV with the exact required header if it is missing, loads rows with `csv.DictReader`, converts stored values to Python numeric types, and rewrites successful changes with `csv.DictWriter`. Writes go to a temporary file in the same directory and then replace the CSV, preserving the header even when there are no rows. IDs are generated from the current millisecond timestamp and guarded by the highest existing and in-process IDs, keeping numeric IDs safe for common JSON clients while avoiding a separate persistent counter and ordinary reuse after deletion/restart.

The in-process lock prevents overlapping read/modify/write operations within one server process. CSV files do not provide cross-process transactions or robust concurrent-write coordination; multiple workers can still race. A production service should use a transactional database with unique constraints and row-level locking.
