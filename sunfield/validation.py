"""Schema validation for one export row. A row either becomes an observation or a dead letter.

Reasons are short codes such as ``invalid_phone``. They never include the row's values,
so they are safe to log and to show in the admin view.
"""

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

MEMBER_ID_PATTERN = r"^SYN-M-\d{6}$"
# North American numbering plan: area code and exchange cannot start with 0 or 1.
_NANP_DIGITS = re.compile(r"^[2-9]\d{2}[2-9]\d{6}$")
GAP_CODES = ("GSD", "CBP")


class MemberRow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    member_id: str = Field(pattern=MEMBER_ID_PATTERN)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    sex: Literal["F", "M"]
    birth_year: int = Field(ge=1900, le=2100)
    preferred_language: Literal["en", "es", "zh"]
    phone: str
    care_manager: str = Field(min_length=1, max_length=100)
    risk_tier: int = Field(ge=1, le=4)
    open_gaps: list[Literal["GSD", "CBP"]]
    last_contact_at: datetime | None = None
    last_contact_outcome: Literal["reached", "voicemail", "no_answer", "wrong_number"] | None = None
    outreach_consent: Literal["granted", "revoked", "unknown"]
    deceased_date: date | None = None

    @field_validator("phone")
    @classmethod
    def _phone_is_a_valid_us_number(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if not _NANP_DIGITS.match(digits):
            raise ValueError("invalid_phone")
        return value

    @field_validator("last_contact_at")
    @classmethod
    def _contact_time_has_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("contact_time_without_timezone")
        return value

    @model_validator(mode="after")
    def _contact_fields_agree(self, info: ValidationInfo) -> "MemberRow":
        if (self.last_contact_at is None) != (self.last_contact_outcome is None):
            raise ValueError("contact_time_and_outcome_disagree")
        snapshot: date | None = (info.context or {}).get("snapshot_date")
        if snapshot is not None:
            if self.deceased_date is not None and self.deceased_date > snapshot:
                raise ValueError("deceased_after_snapshot")
            if self.last_contact_at is not None and self.last_contact_at.date() > snapshot:
                raise ValueError("contact_after_snapshot")
        return self


class ClaimRow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    member_id: str = Field(pattern=MEMBER_ID_PATTERN)
    code: str = Field(pattern=r"^[A-Z0-9][A-Z0-9-]{0,31}$")
    service_date: date
    received_date: date
    note: Literal["closes_gap", "informational"]

    @model_validator(mode="after")
    def _dates_and_gap_codes(self) -> "ClaimRow":
        if self.received_date < self.service_date:
            raise ValueError("received_before_service")
        if self.note == "closes_gap" and self.code not in GAP_CODES:
            raise ValueError("closes_gap_on_unknown_code")
        return self


class RowRejected(Exception):
    """Raised with a short reason code when a row cannot be accepted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reason_from(error: ValidationError) -> str:
    first = error.errors()[0]
    location = first["loc"]
    if location:
        return f"invalid_{location[0]}"[:64]
    # Model-level errors: our own codes arrive as "Value error, <code>".
    return str(first["msg"]).removeprefix("Value error, ")[:64]


def validate_member(raw: Any, snapshot_date: date) -> MemberRow:
    if not isinstance(raw, dict):
        raise RowRejected("not_an_object")
    try:
        return MemberRow.model_validate(raw, context={"snapshot_date": snapshot_date})
    except ValidationError as error:
        raise RowRejected(_reason_from(error)) from error


def validate_claim(raw: Any) -> ClaimRow:
    if not isinstance(raw, dict):
        raise RowRejected("not_an_object")
    try:
        return ClaimRow.model_validate(raw)
    except ValidationError as error:
        raise RowRejected(_reason_from(error)) from error
