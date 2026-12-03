from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, EmailStr, Field, field_validator


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    full_name: str
    must_change_password: bool


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class ClassIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name is required")
        return v


class ClassOut(BaseModel):
    id: int
    name: str


class TeacherIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    class_ids: list[int] = []


class StudentIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    admission_no: str = Field(min_length=1, max_length=40)
    parent_name: str = Field(min_length=1, max_length=120)
    parent_email: EmailStr
    class_id: int


class StudentOut(BaseModel):
    id: int
    full_name: str
    admission_no: str
    class_id: int | None
    class_name: str | None
    parent_email: str


class CredentialsOut(BaseModel):
    """Returned once when an account is created or reset."""

    user_id: int
    email: str
    temporary_password: str | None  # None when an existing parent account was reused


class RosterStudent(BaseModel):
    id: int
    full_name: str
    admission_no: str


class RosterClass(BaseModel):
    id: int
    name: str
    students: list[RosterStudent]


class AttendanceOut(BaseModel):
    id: int
    student_id: int
    class_id: int | None
    kind: str
    occurred_at: AwareDatetime
    source: str


class SyncRecordIn(BaseModel):
    client_id: UUID
    student_id: int
    class_id: int
    kind: Literal["in", "out"]
    occurred_at: AwareDatetime  # ISO 8601 with timezone, e.g. 2026-10-12T07:45:00Z
    source: Literal["tick", "face"] = "tick"


class SyncIn(BaseModel):
    records: list[SyncRecordIn] = Field(max_length=500)


class SyncResultItem(BaseModel):
    client_id: UUID
    status: Literal["created", "duplicate", "rejected"]
    reason: str | None = None


class SyncOut(BaseModel):
    results: list[SyncResultItem]
