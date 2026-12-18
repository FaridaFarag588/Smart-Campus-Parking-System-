# This builds a fictional campus with accounts and parking lots. The adjustable clock lets a
# demonstration reach an expiry date without making the user wait days or changing the
# computer's clock.

"""Fictional university directory and demonstration lots."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from . import *


class DemoClock:
    def __init__(self):
        self.offset = timedelta()

    def now(self):
        return datetime.now(timezone.utc) + self.offset

    def advance(self, minutes):
        require(minutes > 0, "Advance by a positive number of minutes.")
        self.offset += timedelta(minutes=minutes)


# Build a reproducible campus for the console and diagram scenarios.
def create_demo():
    clock = DemoClock()
    system = ParkingSystem(clock.now)
    for user in (
        UniversityMember("student", "Mariam Hassan", "student@campus.example"),
        UniversityMember("student2", "Sara Ahmed", "student2@campus.example"),
        UniversityMember(
            "faculty",
            "Omar Salem",
            "faculty@campus.example",
            member_type=MemberType.FACULTY,
        ),
        UniversityMember(
            "staff", "Nour Ali", "staff@campus.example", member_type=MemberType.STAFF
        ),
        AdministrationSystem("admin", "Administration", "admin@campus.example"),
        SecurityGuard(
            "guard", "Gate Security", "guard@campus.example", badge_number="G01"
        ),
        EnforcementOfficer(
            "officer", "Enforcement", "officer@campus.example", badge_number="E01"
        ),
    ):
        system.provision_user(user, "Campus-demo-2026")
    for name, zone, size in (
        ("Student Court", ZoneType.STUDENT, 2),
        ("Faculty Court", ZoneType.FACULTY_STAFF, 2),
        ("Visitor Court", ZoneType.VISITOR, 2),
        ("Accessible Court", ZoneType.ACCESSIBLE, 1),
    ):
        system.add_lot(name, zone, size)
    system.violation_types.extend(
        (
            ViolationType(
                "UNAUTHORIZED_ZONE", "Parked in an unassigned zone", Decimal("200")
            ),
            ViolationType("NO_PERMIT", "No valid permit", Decimal("200")),
            ViolationType("OBSTRUCTION", "Obstructing a lane", Decimal("350")),
        )
    )
    system.sso.add(
        "20255078",
        "Sara Ahmed Ali",
        "sara@campus.example",
        MemberType.STUDENT,
        "Campus-demo-2026",
    )
    return system, clock

def create_demo_vehicle(*args, **kwargs):
    """A fictional vehicle with a supplied expiry date for runnable examples.
    Approval still requires its uploaded license and an administrator's decision.
    """
    from .permits import Vehicle
    car = Vehicle(*args, **kwargs)
    car.license_expires_at = datetime(2040, 1, 1, tzinfo=timezone.utc)
    return car
