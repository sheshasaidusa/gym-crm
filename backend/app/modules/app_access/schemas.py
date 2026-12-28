import re
import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.members.status import Status

AppState = Literal["none", "code", "using", "off"]


class AppAccessItem(BaseModel):
    member_id: uuid.UUID
    name: str
    phone: str
    membership_status: Status
    state: AppState
    can_make_code: bool
    code: str | None  # only while it can still be used
    code_expires_at: datetime | None
    joined_at: datetime | None
    last_opened_at: datetime | None
    turned_off_at: datetime | None


class AppAccessCounts(BaseModel):
    all: int = 0
    none: int = 0
    code: int = 0
    using: int = 0
    off: int = 0


class MakeCodesIn(BaseModel):
    member_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class SkippedMember(BaseModel):
    member_id: uuid.UUID
    name: str
    reason: Literal["using", "has_code", "no_membership"]


class MakeCodesOut(BaseModel):
    made: int
    skipped: list[SkippedMember]


# --- Called by the app's server functions -------------------------------------------------


class LinkIn(BaseModel):
    code: str = Field(max_length=20)
    app_user_id: uuid.UUID
    app_gym_id: uuid.UUID

    @field_validator("code")
    @classmethod
    def _tidy(cls, v: str) -> str:
        """People type "abcd-2345"."""
        return re.sub(r"[^A-Z0-9]", "", v.upper())


class LinkOut(BaseModel):
    app_gym_id: uuid.UUID
    first_name: str
    open_until: date | None  # last day the app stays open; null = locked
    locks_at: datetime | None  # the exact moment that day ends at the gym


class UnlinkIn(BaseModel):
    app_user_id: uuid.UUID
