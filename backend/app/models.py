"""Imports every model so SQLAlchemy metadata (and Alembic autogenerate) sees all tables."""

from app.core.db import Base
from app.modules.ai_plans.models import AIPlan
from app.modules.app_access.models import AppAccessChange
from app.modules.attendance.models import Attendance, Device
from app.modules.audit.models import AuditLog
from app.modules.auth.models import User
from app.modules.checkups.models import CheckUp, CheckUpPhoto
from app.modules.finance.models import Expense, Payment
from app.modules.gyms.models import Branch, Gym, Invite, StaffMembership
from app.modules.imports.models import ImportJob
from app.modules.leads.models import Lead, LeadActivity
from app.modules.member_app.models import MemberAccount
from app.modules.members.models import Member, Membership
from app.modules.notifications.models import Notification
from app.modules.plans.models import Plan
from app.modules.reminders.models import ReminderLog
from app.modules.workouts.models import WorkoutSession

__all__ = [
    "AIPlan",
    "AppAccessChange",
    "Attendance",
    "AuditLog",
    "Base",
    "Branch",
    "CheckUp",
    "CheckUpPhoto",
    "Device",
    "Expense",
    "Gym",
    "ImportJob",
    "Invite",
    "Lead",
    "LeadActivity",
    "Member",
    "MemberAccount",
    "Membership",
    "Notification",
    "Payment",
    "Plan",
    "ReminderLog",
    "StaffMembership",
    "User",
    "WorkoutSession",
]
