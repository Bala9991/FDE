import csv
import os
import tempfile
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CSV_PATH = Path(__file__).with_name("inventory.csv")
CSV_FIELDS = [
    "product_id",
    "product_name",
    "category",
    "unit_price",
    "quantity",
    "reorder_level",
]
NonEmptyText = Annotated[str, Field(min_length=1)]
StockLevel = Annotated[int, Field(strict=True, ge=0)]
PositivePrice = Annotated[Decimal, Field(gt=0, decimal_places=2)]
PositiveQuantity = Annotated[int, Field(strict=True, gt=0)]
DATA_LOCK = threading.RLock()
_last_issued_id = 0

app = FastAPI(title="Inventory and Stock Management")


class ProductFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_name: NonEmptyText
    category: NonEmptyText
    unit_price: PositivePrice
    quantity: StockLevel
    reorder_level: StockLevel

    @field_validator("product_name", "category")
    @classmethod
    def strip_non_empty_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value


class NewProduct(ProductFields):
    pass


class ReplaceProduct(ProductFields):
    pass


class PatchProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_name: NonEmptyText | None = None
    category: NonEmptyText | None = None
    unit_price: PositivePrice | None = None
    quantity: StockLevel | None = None
    reorder_level: StockLevel | None = None

    @field_validator("product_name", "category")
    @classmethod
    def strip_non_empty_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value

    @model_validator(mode="after")
    def reject_null_values(self) -> "PatchProduct":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class QuantityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: PositiveQuantity


def _ensure_csv_exists() -> None:
    if not CSV_PATH.exists():
        with CSV_PATH.open("w", newline="", encoding="utf-8") as csv_file:
            csv.DictWriter(csv_file, fieldnames=CSV_FIELDS).writeheader()


_ensure_csv_exists()


def _read_products() -> list[dict]:
    _ensure_csv_exists()
    with CSV_PATH.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames != CSV_FIELDS:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="inventory.csv has an invalid header",
            )
        try:
            return [
                {
                    **row,
                    "product_id": int(row["product_id"]),
                    "unit_price": Decimal(row["unit_price"]),
                    "quantity": int(row["quantity"]),
                    "reorder_level": int(row["reorder_level"]),
                }
                for row in reader
            ]
        except (TypeError, ValueError, KeyError, ArithmeticError) as error:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="inventory.csv contains an invalid record",
            ) from error


def _write_products(products: list[dict]) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            dir=CSV_PATH.parent,
            delete=False,
        ) as csv_file:
            temporary_path = Path(csv_file.name)
            writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(products)
        for attempt in range(5):
            try:
                os.replace(temporary_path, CSV_PATH)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _get_product(products: list[dict], product_id: int) -> dict:
    for product in products:
        if product["product_id"] == product_id:
            return product
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Product not found",
    )


def _product_response(product: dict) -> dict:
    record = dict(product)
    price = product["unit_price"]
    record["unit_price"] = int(price) if price == price.to_integral_value() else float(price)
    return record


def _json_decimal(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _validate_unique_name(
    product: dict,
    products: list[dict],
) -> None:
    normalized_name = product["product_name"].casefold()
    if any(
        row["product_name"].casefold() == normalized_name
        and row["product_id"] != product["product_id"]
        for row in products
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this name already exists",
        )


def _new_product_id(products: list[dict]) -> int:
    global _last_issued_id
    largest_existing_id = max(
        (product["product_id"] for product in products),
        default=0,
    )
    _last_issued_id = max(
        time.time_ns() // 1_000_000,
        largest_existing_id + 1,
        _last_issued_id + 1,
    )
    return _last_issued_id


@app.get("/products")
def list_products(
    category: str | None = Query(default=None),
    low_stock: bool | None = Query(default=None),
) -> list[dict]:
    with DATA_LOCK:
        products = _read_products()
    normalized_category = category.strip().casefold() if category is not None else None
    return [
        _product_response(product)
        for product in products
        if (
            normalized_category is None
            or product["category"].casefold() == normalized_category
        )
        and (
            low_stock is None
            or (product["quantity"] <= product["reorder_level"]) == low_stock
        )
    ]


@app.get("/products/{product_id}")
def get_product(product_id: int) -> dict:
    with DATA_LOCK:
        return _product_response(_get_product(_read_products(), product_id))


@app.post("/products", status_code=status.HTTP_201_CREATED)
def create_product(product_data: NewProduct) -> dict:
    with DATA_LOCK:
        products = _read_products()
        record = product_data.model_dump()
        record["product_id"] = _new_product_id(products)
        _validate_unique_name(record, products)
        products.append(record)
        _write_products(products)
        return _product_response(record)


@app.put("/products/{product_id}")
def replace_product(product_id: int, product_data: ReplaceProduct) -> dict:
    with DATA_LOCK:
        products = _read_products()
        current = _get_product(products, product_id)
        record = product_data.model_dump()
        record["product_id"] = product_id
        _validate_unique_name(record, products)
        products[products.index(current)] = record
        _write_products(products)
        return _product_response(record)


@app.patch("/products/{product_id}")
def patch_product(product_id: int, product_data: PatchProduct) -> dict:
    with DATA_LOCK:
        products = _read_products()
        current = _get_product(products, product_id)
        record = {**current, **product_data.model_dump(exclude_unset=True)}
        _validate_unique_name(record, products)
        products[products.index(current)] = record
        _write_products(products)
        return _product_response(record)


@app.delete(
    "/products/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_product(product_id: int) -> Response:
    with DATA_LOCK:
        products = _read_products()
        current = _get_product(products, product_id)
        if current["quantity"] != 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A product can be deleted only when its quantity is zero",
            )
        products.remove(current)
        _write_products(products)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/products/{product_id}/sell")
def sell_product(product_id: int, sale: QuantityRequest) -> dict:
    with DATA_LOCK:
        products = _read_products()
        product = _get_product(products, product_id)
        if sale.quantity > product["quantity"]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Insufficient stock for this sale",
            )
        remaining_quantity = product["quantity"] - sale.quantity
        product["quantity"] = remaining_quantity
        _write_products(products)
        return {
            "product_id": product_id,
            "sold_quantity": sale.quantity,
            "remaining_quantity": remaining_quantity,
            "total_amount": _json_decimal(product["unit_price"] * sale.quantity),
        }


@app.post("/products/{product_id}/restock")
def restock_product(product_id: int, restock: QuantityRequest) -> dict:
    with DATA_LOCK:
        products = _read_products()
        product = _get_product(products, product_id)
        new_quantity = product["quantity"] + restock.quantity
        product["quantity"] = new_quantity
        _write_products(products)
        return {
            "product_id": product_id,
            "added_quantity": restock.quantity,
            "new_quantity": new_quantity,
        }
