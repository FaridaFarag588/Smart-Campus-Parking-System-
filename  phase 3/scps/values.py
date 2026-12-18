# These are the common words and checks used throughout the program. Status lists define the
# allowed states. The validation functions give every caller the same rules for reading numbers,
# plates, email addresses and dates.

"""Shared types and validation for the parking program."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import re
import unicodedata


class ParkingError(ValueError):
    """An expected business-rule error that the menu can safely display."""


class MemberType(str, Enum):
    STUDENT = "student"
    FACULTY = "faculty"
    STAFF = "staff"


class PermitType(str, Enum):
    STUDENT = "student"
    FACULTY_STAFF = "faculty_staff"
    VISITOR = "visitor"
    ACCESSIBLE = "accessible"


ZoneType = PermitType


class PermitStatus(str, Enum):
    PENDING_VERIFICATION = "pending"
    ISSUED = "issued"
    REJECTED = "rejected"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class PassStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    USED = "used"
    EXPIRED = "expired"


class FineStatus(str, Enum):
    RECORDED = "recorded"
    UNPAID = "unpaid"
    PAID = "paid"
    OVERDUE = "overdue"
    UNDER_REVIEW = "under_review"
    CANCELLED = "cancelled"


class PaymentStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"


class ReservationStatus(str, Enum):
    HELD = "held"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    USED = "used"


def require(condition, message):
    if not condition:
        raise ParkingError(message)


def text(value, field):
    require(isinstance(value, str) and bool(value.strip()), field + " is required.")
    return value.strip()


def email(value):
    value = text(value, "Email")
    require(
        bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value)), "Enter a valid email."
    )
    return value


# Use one normalized plate representation for registration and gate lookup.
def plate(value):
    value = unicodedata.normalize("NFKC", text(value, "Plate")).upper()
    normalized = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c for c in value if c.isalnum()
    )
    require(2 <= len(normalized) <= 24, "Plate must contain 2 to 24 letters or digits.")
    return normalized


def instant(value):
    require(
        isinstance(value, datetime) and value.tzinfo is not None,
        "Use a date with a timezone.",
    )
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class GuestDetails:
    name: str
    email: str
    plate: str
    national_id: str
    purpose: str
    valid_from: datetime
    valid_to: datetime
    lot_id: str = ""
    automatic: bool = False
    make: str = ""
    model: str = ""
    color: str = ""


@dataclass(frozen=True)
class CardDetails:
    """Only deterministic demo tokens are accepted. Never enter real card details."""

    token: str = "approve"
    request_id: str = ""
    method: str = "card"


@dataclass(frozen=True)
class AccessDecision:
    granted: bool
    reason: str
    event_id: str
