import uuid

from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin


class AppAccessChange(IdMixin, TenantMixin, TimestampMixin, Base):
    """The gym app still has to be told where this app account stands. It holds no state: what
    is sent is worked out at that moment. Written with the change itself, so neither can be
    lost, and removed once the app has answered (see sync.py)."""

    __tablename__ = "app_access_changes"

    app_user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
