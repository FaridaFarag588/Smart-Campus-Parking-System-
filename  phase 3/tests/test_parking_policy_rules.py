# These tests change policy inputs and advance the demonstration clock to decision boundaries.
# They check the resulting dates and permissions, including how earlier saved records behave
# with newer policy settings.

"""Check the chosen policies, saved-data compatibility and public UML contracts."""

from scps.demo import create_demo_vehicle

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from scps.campus_rules import CAIRO

# Load the same bundled QR implementation that ships with the prototype.
import bundled_qr_test_setup
from scps import *
from scps.policy import ParkingPolicy
from scps.system import ParkingSystem
from scps.scenarios import Scenario
from scps.storage import ProgramStore


class ChosenPolicyTests(unittest.TestCase):
    def context(self):
        c = Scenario("chosen campus policies")
        self.addCleanup(c.directory.cleanup)
        return c

    # Test dates on either side of the semester boundary. An approval must use the
    # intended term.
    def test_semester_calendar_and_exact_boundaries(self):
        examples = (
            (
                datetime(2027, 1, 31, 23, 59, tzinfo=CAIRO),
                datetime(2027, 2, 1, tzinfo=CAIRO),
            ),
            (
                datetime(2027, 2, 1, tzinfo=CAIRO),
                datetime(2027, 7, 1, tzinfo=CAIRO),
            ),
            (
                datetime(2027, 7, 1, tzinfo=CAIRO),
                datetime(2027, 9, 1, tzinfo=CAIRO),
            ),
            (
                datetime(2027, 9, 1, tzinfo=CAIRO),
                datetime(2028, 2, 1, tzinfo=CAIRO),
            ),
        )
        for now, expected in examples:
            with self.subTest(now=now):
                system = ParkingSystem(lambda: now)
                self.assertEqual(expected, system.semester_end())

    # Move the clock to the point where expiry and suspension overlap. An expired permit
    # cannot regain access.
    def test_expiry_precedes_suspension_restoration_at_term_boundary(self):
        c = self.context()
        _, permit = c.member()
        permit.suspend(1)
        c.clock.offset += permit.expiryDate - c.system.now() + timedelta(seconds=1)
        c.system.tick()
        self.assertEqual(PermitStatus.EXPIRED, permit.status)
        self.assertFalse(permit.isValid())

    # Supply a different calendar, due interval and cache interval, then check the dates
    # the workflows actually use.
    def test_custom_calendar_due_interval_and_cache_interval_are_used(self):
        c = self.context()
        c.system.policy = replace(
            c.system.policy,
            semester_boundary_months=(4, 10),
            fine_due_days=7,
            offline_cache_minutes=3,
        )
        car, permit = c.member()
        self.assertEqual(
            (2027, 4, 1),
            (permit.expiryDate.astimezone(CAIRO).year, permit.expiryDate.astimezone(CAIRO).month, permit.expiryDate.astimezone(CAIRO).day),
        )
        c.citation()
        fine = c.system.fines[0]
        self.assertEqual(timedelta(days=7), fine.due_at - fine.issue_date)
        c.gate.prepare_offline_cache(c.guard)
        prepared = c.gate.cache_expiry
        self.assertLessEqual(prepared - c.system.now(), timedelta(minutes=3))
        c.gate.is_online = False
        c.clock.advance(4)
        self.assertFalse(c.gate.validate_entry(c.guard, car.plateNumber).granted)

    # Run overdue processing more than once. The same unpaid fine must not start a fresh
    # suspension on every check.
    def test_overdue_penalty_is_applied_once_and_uses_policy_days(self):
        c = self.context()
        c.system.policy = replace(
            c.system.policy, fine_due_days=1, overdue_suspension_days=5
        )
        _, permit = c.member()
        c.citation()
        fine = c.system.fines[0]
        c.clock.advance(1441)
        c.system.tick()
        self.assertEqual(FineStatus.OVERDUE, fine.status)
        self.assertEqual(PermitStatus.SUSPENDED, permit.status)
        until = permit.suspended_until
        self.assertLessEqual(until - c.system.now(), timedelta(days=5))
        c.clock.advance(1)
        c.system.tick()
        self.assertEqual(until, permit.suspended_until)
        c.student.payFine(fine.fineId, CardDetails("approve"))
        self.assertEqual(FineStatus.PAID, fine.status)
        self.assertEqual(until, permit.suspended_until)

    # Compare guest requests before and after a previous guest visit is completed.
    def test_automatic_guest_approval_requires_completed_visit(self):
        c = self.context()
        faculty = c.system.authenticate("faculty", "Campus-demo-2026")
        details = GuestDetails(
            "Guest",
            "guest@campus.example",
            "FIRST1",
            "demo-reference",
            "Research",
            c.system.now() + timedelta(minutes=1),
            c.system.now() + timedelta(hours=2),
            c.system.lots[2].lotId,
            True,
            "Toyota",
            "Corolla",
            "White",
        )
        first = faculty.requestGuestPass(details)
        self.assertEqual(PassStatus.PENDING, first.status)
        c.admin.approveGuestPass(first.passId)
        c.clock.advance(2)
        gate = c.system.gates[2]
        self.assertTrue(
            gate.validate_entry(c.guard, first.details.plate, first.qrCode).granted
        )
        pending_details = replace(
            details,
            plate="STILLINSIDE",
            valid_from=c.system.now() + timedelta(minutes=1),
            valid_to=c.system.now() + timedelta(hours=2),
        )
        self.assertEqual(
            PassStatus.PENDING, faculty.requestGuestPass(pending_details).status
        )
        c.system.exit(c.guard, gate.gateId, first.details.plate)
        second_details = replace(
            details,
            plate="NEXT1",
            valid_from=c.system.now() + timedelta(minutes=1),
            valid_to=c.system.now() + timedelta(hours=2),
        )
        second = faculty.requestGuestPass(second_details)
        self.assertEqual(PassStatus.APPROVED, second.status)

    # Compare students and hosts with outstanding fines against the automatic approval
    # requirements.
    def test_students_and_members_with_open_fines_receive_manual_review(self):
        c = self.context()
        student_previous = c.guest()
        student_previous.approve()
        c.clock.advance(2)
        student_previous.markUsed()
        student_details = replace(
            student_previous.details,
            national_id="another-id",
            plate="STUDENT2",
            valid_from=c.system.now() + timedelta(minutes=1),
            valid_to=c.system.now() + timedelta(hours=2),
            automatic=True,
        )
        self.assertEqual(
            PassStatus.PENDING, c.student.requestGuestPass(student_details).status
        )

        faculty = c.system.authenticate("faculty", "Campus-demo-2026")
        car = create_demo_vehicle("FAC123", "A", "B", "C")
        faculty.register(faculty.fullName, faculty.universityId, car)
        previous = c.guest("FACGUEST1", host=faculty)
        previous.approve()
        c.clock.advance(2)
        previous.markUsed()
        c.system.observed_lot = c.lot
        c.officer.logViolation(car.plateNumber, ViolationType.NO_PERMIT, c.photo)
        details = replace(
            previous.details,
            national_id="another-id",
            plate="FACGUEST2",
            valid_from=c.system.now() + timedelta(minutes=1),
            valid_to=c.system.now() + timedelta(hours=2),
            automatic=True,
        )
        self.assertEqual(PassStatus.PENDING, faculty.requestGuestPass(details).status)

    # Approve accessible parking and inspect the saved reviewer and verification time.
    def test_accessible_approval_records_administrator_and_verification_time(self):
        c = self.context()
        car = create_demo_vehicle("ACCESS1", "A", "B", "C")
        c.student.register(c.student.fullName, c.student.universityId, car)
        permit = c.student.requestPermit(car.vehicleId, c.pdf)
        c.system.review_permit(c.admin, permit.permitId, True, accessible_verified=True)
        self.assertEqual(c.admin.userId, permit.accessible_verified_by)
        self.assertIsNotNone(permit.accessible_verified_at)
        self.assertEqual(PermitType.ACCESSIBLE, permit.type)
        self.assertTrue(permit.allows(c.system.lots[3]))
        self.assertFalse(permit.allows(c.system.lots[0]))

    # Try to issue the accessible permit without a recorded confirmation and check that
    # approval is refused.
    def test_accessible_type_cannot_be_issued_without_administrative_confirmation(self):
        c = self.context()
        _, permit = c.member(approved=False)
        permit.type = PermitType.ACCESSIBLE
        with self.assertRaises(ParkingError):
            permit.approve(c.admin.userId)
        with self.assertRaises(ParkingError):
            c.system.review_permit(
                c.student, permit.permitId, True, accessible_verified=True
            )
        self.assertEqual(PermitStatus.PENDING_VERIFICATION, permit.status)

    # Disconnect without preparing the cache. Check both the denied entry and the queued
    # audit event.
    def test_offline_entry_without_cache_is_denied_and_queued(self):
        c = self.context()
        car, _ = c.member()
        c.gate.is_online = False
        decision = c.gate.validate_entry(c.guard, car.plateNumber)
        self.assertFalse(decision.granted)
        self.assertIn("unavailable", decision.reason)
        self.assertFalse(c.gate.barrier_open)
        self.assertEqual(1, len(c.gate.offline_events))
        c.gate.is_online = True
        self.assertEqual(1, c.gate.sync_offline_events(c.guard))

    # Load invalid settings and verify that the program reports a policy error.
    def test_invalid_policy_values_are_rejected(self):
        for values in (
            {"fine_due_days": 0},
            {"fine_due_days": True},
            {"offline_cache_minutes": 61},
            {"semester_boundary_months": (7, 2)},
            {"semester_boundary_months": (13,)},
            {"auto_guest_roles": ("unknown",)},
            {"auto_guest_require_clear_fines": "yes"},
        ):
            with self.subTest(values=values), self.assertRaises(ParkingError):
                ParkingPolicy(**values)
        c = self.context()
        file = c.root / "policies.json"
        file.write_text('{"unexpected": 3}', encoding="utf-8")
        with self.assertRaises(ParkingError):
            ParkingPolicy.load(file)

    # Open an older snapshot. Defaults should supply new settings without changing
    # deadlines already recorded.
    def test_legacy_snapshot_loads_with_default_policy_without_changing_existing_deadlines(
        self,
    ):
        c = self.context()
        _, permit = c.member()
        c.citation()
        original_due = c.system.fines[0].due_at
        original_expiry = permit.expiryDate
        store = ProgramStore(c.root / "state.json")
        store.save(c.system, c.clock)
        data = json.loads(store.path.read_text())
        self.assertNotIn("policy", data["state"])
        for row in data["objects"].values():
            if row["class"] == "Permit":
                row["fields"].pop("accessible_verified_by", None)
                row["fields"].pop("accessible_verified_at", None)
        store.path.write_text(json.dumps(data), encoding="utf-8")
        loaded, clock = store.load()
        self.assertEqual(original_due, loaded.fines[0].due_at)
        self.assertEqual(original_expiry, loaded.permits[0].expiryDate)
        self.assertEqual(ParkingPolicy.load(), loaded.policy)


if __name__ == "__main__":
    unittest.main()
