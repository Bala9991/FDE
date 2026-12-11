import csv
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CSV_PATH = Path(__file__).with_name("enrollments.csv")
CSV_FIELDS = [
    "enrollment_id",
    "student_name",
    "email",
    "course",
    "fee_paid",
    "status",
]
COURSE_FEES = {"Python": 12000, "Playwright": 15000, "FastAPI": 10000}
Course = Literal["Python", "Playwright", "FastAPI"]
EnrollmentStatus = Literal["Active", "Completed", "Cancelled"]
NonEmptyName = Annotated[str, Field(min_length=1)]
NonNegativeInteger = Annotated[int, Field(strict=True, ge=0)]
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DATA_LOCK = threading.RLock()
_last_issued_id = 0

app = FastAPI(title="Course Enrollment Management")


class EnrollmentFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_name: NonEmptyName
    email: str
    course: Course
    fee_paid: NonNegativeInteger

    @field_validator("student_name")
    @classmethod
    def strip_student_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("student_name cannot be empty")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("email must have a valid email format")
        return value

    @model_validator(mode="after")
    def validate_fee(self) -> "EnrollmentFields":
        if self.fee_paid > COURSE_FEES[self.course]:
            raise ValueError("fee_paid cannot exceed the selected course fee")
        return self


class NewEnrollment(EnrollmentFields):
    pass


class ReplaceEnrollment(EnrollmentFields):
    status: EnrollmentStatus


class PatchEnrollment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_name: NonEmptyName | None = None
    email: str | None = None
    course: Course | None = None
    fee_paid: NonNegativeInteger | None = None
    status: EnrollmentStatus | None = None

    @field_validator("student_name")
    @classmethod
    def strip_student_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("student_name cannot be empty")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("email must have a valid email format")
        return value

    @model_validator(mode="after")
    def reject_null_values(self) -> "PatchEnrollment":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


def _ensure_csv_exists() -> None:
    if not CSV_PATH.exists():
        with CSV_PATH.open("w", newline="", encoding="utf-8") as csv_file:
            csv.DictWriter(csv_file, fieldnames=CSV_FIELDS).writeheader()


_ensure_csv_exists()


def _read_enrollments() -> list[dict]:
    _ensure_csv_exists()
    with CSV_PATH.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames != CSV_FIELDS:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="enrollments.csv has an invalid header",
            )
        try:
            return [
                {
                    **row,
                    "enrollment_id": int(row["enrollment_id"]),
                    "fee_paid": int(row["fee_paid"]),
                }
                for row in reader
            ]
        except (TypeError, ValueError, KeyError) as error:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="enrollments.csv contains an invalid record",
            ) from error


def _write_enrollments(enrollments: list[dict]) -> None:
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
            writer.writerows(enrollments)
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


def _get_enrollment(enrollments: list[dict], enrollment_id: int) -> dict:
    for enrollment in enrollments:
        if enrollment["enrollment_id"] == enrollment_id:
            return enrollment
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Enrollment not found",
    )


def _validate_business_rules(
    enrollment: dict,
    enrollments: list[dict],
    current: dict | None = None,
) -> None:
    if enrollment["fee_paid"] > COURSE_FEES[enrollment["course"]]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="fee_paid cannot exceed the selected course fee",
        )

    normalized_email = enrollment["email"].casefold()
    if any(
        row["email"].casefold() == normalized_email
        and row["enrollment_id"] != enrollment["enrollment_id"]
        for row in enrollments
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An enrollment with this email already exists",
        )

    if enrollment["status"] == "Completed" and enrollment["fee_paid"] != COURSE_FEES[
        enrollment["course"]
    ]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An enrollment can be completed only after the full course fee is paid",
        )

    if current and current["status"] == "Cancelled" and enrollment["status"] != "Cancelled":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A cancelled enrollment cannot be reactivated or completed",
        )


def _new_enrollment_id(enrollments: list[dict]) -> int:
    global _last_issued_id
    largest_existing_id = max(
        (row["enrollment_id"] for row in enrollments),
        default=0,
    )
    _last_issued_id = max(
        time.time_ns() // 1_000_000,
        largest_existing_id + 1,
        _last_issued_id + 1,
    )
    return _last_issued_id


@app.get("/enrollments")
def list_enrollments(
    course: Course | None = Query(default=None),
    status_filter: EnrollmentStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
) -> list[dict]:
    with DATA_LOCK:
        enrollments = _read_enrollments()
    search_term = search.casefold() if search is not None else None
    return [
        enrollment
        for enrollment in enrollments
        if (course is None or enrollment["course"] == course)
        and (status_filter is None or enrollment["status"] == status_filter)
        and (
            search_term is None
            or search_term in enrollment["student_name"].casefold()
        )
    ]


@app.get("/enrollments/{enrollment_id}")
def get_enrollment(enrollment_id: int) -> dict:
    with DATA_LOCK:
        return _get_enrollment(_read_enrollments(), enrollment_id)


@app.post("/enrollments", status_code=status.HTTP_201_CREATED)
def create_enrollment(enrollment_data: NewEnrollment) -> dict:
    with DATA_LOCK:
        enrollments = _read_enrollments()
        record = enrollment_data.model_dump()
        record.update(
            enrollment_id=_new_enrollment_id(enrollments),
            status="Active",
        )
        _validate_business_rules(record, enrollments)
        enrollments.append(record)
        _write_enrollments(enrollments)
        return record


@app.put("/enrollments/{enrollment_id}")
def replace_enrollment(
    enrollment_id: int,
    enrollment_data: ReplaceEnrollment,
) -> dict:
    with DATA_LOCK:
        enrollments = _read_enrollments()
        current = _get_enrollment(enrollments, enrollment_id)
        record = enrollment_data.model_dump()
        record["enrollment_id"] = enrollment_id
        _validate_business_rules(record, enrollments, current)
        enrollments[enrollments.index(current)] = record
        _write_enrollments(enrollments)
        return record


@app.patch("/enrollments/{enrollment_id}")
def patch_enrollment(
    enrollment_id: int,
    enrollment_data: PatchEnrollment,
) -> dict:
    with DATA_LOCK:
        enrollments = _read_enrollments()
        current = _get_enrollment(enrollments, enrollment_id)
        record = {**current, **enrollment_data.model_dump(exclude_unset=True)}
        _validate_business_rules(record, enrollments, current)
        enrollments[enrollments.index(current)] = record
        _write_enrollments(enrollments)
        return record


@app.delete(
    "/enrollments/{enrollment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_enrollment(enrollment_id: int) -> Response:
    with DATA_LOCK:
        enrollments = _read_enrollments()
        current = _get_enrollment(enrollments, enrollment_id)
        enrollments.remove(current)
        _write_enrollments(enrollments)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
