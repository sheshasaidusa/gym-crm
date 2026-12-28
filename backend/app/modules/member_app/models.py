import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin, UTCDateTime


class MemberAccount(IdMixin, TenantMixin, TimestampMixin, Base):
    """How a member signs in: the web version (phone + PIN) and the gym app (a one-time code
    that ties their app account to them). Kept apart from `members` so neither the PIN hash
    nor a code can leak through a member response. One row per member, created when staff
    first send an activation link or make a code."""

    __tablename__ = "member_accounts"
    __table_args__ = (
        # One app account is one member per gym; it can belong to members of other gyms.
        UniqueConstraint("gym_id", "app_user_id", name="uq_member_accounts_gym_id_app_user_id"),
    )

    member_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("members.id", ondelete="CASCADE"), unique=True
    )
    pin_hash: Mapped[str | None] = mapped_column(String(255))  # null until they set a PIN
    # Only the SHA-256 of the link token is stored, so a database leak can't activate accounts.
    activation_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    activation_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Bumped on every PIN reset or disable; tokens carry the value they were issued under.
    token_version: Mapped[int] = mapped_column(Integer, default=1)

    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    # --- Gym app (see app_access). Independent of the PIN columns above. ---
    # Readable, because staff show it again until it's used. It stays after use so the app can
    # safely repeat a request that lost its reply; it only ever works for the same app account.
    app_code: Mapped[str | None] = mapped_column(String(8), unique=True)
    app_code_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    app_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)  # Supabase user id
    app_linked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    app_last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    app_off_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # staff turned it off
