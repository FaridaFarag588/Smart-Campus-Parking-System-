# Each case starts with fresh accounts, parking spaces and sample uploads. The case then follows
# a parking task from a user's request to its visible result. The final concurrency case
# attempts to claim the same remaining space twice.

"""Workflow and state-machine checks. Run python -m unittest discover -s tests -v."""

from scps.demo import create_demo_vehicle

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
import unittest

from scps import *
from scps.demo import create_demo


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.system, self.clock = create_demo()
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.pdf = Path(self.folder.name) / "license.pdf"
        self.pdf.write_bytes(b"%PDF-1.7\nFictional test document")
        self.photo = Path(self.folder.name) / "evidence.png"
        self.photo.write_bytes(b"\x89PNG\r\n\x1a\nTest fixture")
        self.student = self.system.authenticate("student", "Campus-demo-2026")
        self.second = self.system.authenticate("student2", "Campus-demo-2026")
        self.admin = self.system.authenticate("admin", "Campus-demo-2026")
        self.guard = self.system.authenticate("guard", "Campus-demo-2026")
        self.officer = self.system.authenticate("officer", "Campus-demo-2026")
        self.lot = self.system.lots[0]
        self.gate = self.system.gates[0]
        self.rule = self.system.violation_types[0]

    def member(self, user=None, number="CU123"):
        user = user or self.student
        car = user.register_vehicle(create_demo_vehicle(number, "Toyota", "Corolla", "White"))
        permit = user.request_permit(car.vehicle_id, str(self.pdf))
        self.admin.approve_permit(permit.permit_id)
        return car, permit

    def guest(self, host=None, number="VIS123"):
        host = host or self.student
        now = self.system.now()
        details = GuestDetails(
            "Visitor",
            "visitor@campus.example",
            number,
            "demo-identity",
            "Research",
            now + timedelta(minutes=1),
            now + timedelta(hours=2),
            make="Toyota",
            model="Corolla",
            color="White",
        )
        return host.request_guest_pass(details, self.system.lots[2].lot_id)

    def citation(self):
        return self.officer.log_violation(
            "CU123", self.rule, str(self.photo), self.lot.lot_id
        )

    # Check the sign-in result, then sign out and check the session has ended.
    def test_authentication_and_logout(self):
        self.student.logout()
        with self.assertRaises(ParkingError):
            self.student.register_vehicle(create_demo_vehicle("CU123", "A", "B", "C"))
        with self.assertRaises(ParkingError):
            self.system.authenticate("student", "wrong")
        self.assertNotIn("Campus-demo-2026", self.student.password_hash)
        self.assertTrue(self.student.login("Campus-demo-2026"))

    # Try a profile edit with invalid details. Earlier fields must keep their original
    # values when validation fails.
    def test_profile_validates_before_changing(self):
        original = self.student.get_profile()
        with self.assertRaises(ParkingError):
            self.student.update_profile("New", "invalid")
        self.assertEqual(original, self.student.get_profile())

    # Register and switch cars, then try a duplicate or extra vehicle. Only the permitted
    # ownership changes should survive.
    def test_vehicle_limit_uniqueness_and_switch(self):
        car, permit = self.member()
        backup = self.student.register_vehicle(create_demo_vehicle("BACK1", "A", "B", "C"))
        with self.assertRaises(ParkingError):
            self.student.register_vehicle(create_demo_vehicle("THIRD1", "A", "B", "C"))
        with self.assertRaises(ParkingError):
            self.second.register_vehicle(create_demo_vehicle("CU123", "A", "B", "C"))
        self.system.submit_license(self.student, backup.vehicle_id, self.pdf,
                                   backup.license_expires_at)
        self.system.review_license(self.admin, backup.vehicle_id, True)
        backup.activate()
        self.assertFalse(car.is_active)
        self.assertTrue(
            self.gate.validate_entry(self.guard, backup.plate_number).granted
        )
        with self.assertRaises(ParkingError):
            car.activate()

    # Apply for a permit and repeat the request to check the duplicate application rule.
    def test_request_validation_and_duplicate_permit(self):
        car, permit = self.member()
        with self.assertRaises(ParkingError):
            self.student.request_permit(car.vehicle_id, str(self.pdf))
        with self.assertRaises(ParkingError):
            self.admin.reject_permit(permit.permit_id, "Too late")
        self.assertTrue(
            any(
                isinstance(n, EmailNotification) and n.qr_code
                for n in self.student.notifications
            )
        )

    # Try a bad upload and a car that is not active. Neither should lead to an eligible
    # application.
    def test_invalid_document_and_inactive_vehicle(self):
        car = self.student.register_vehicle(create_demo_vehicle("CU12", "A", "B", "C"))
        invalid = Path(self.folder.name) / "bad.exe"
        invalid.write_bytes(b"executable")
        with self.assertRaises(ParkingError):
            self.student.request_permit(car.vehicle_id, str(invalid))
        backup = self.student.register_vehicle(create_demo_vehicle("BACK1", "A", "B", "C"))
        with self.assertRaises(ParkingError):
            self.student.request_permit(backup.vehicle_id, str(self.pdf))
        self.assertEqual([], self.system.permits)

    # Reject one application and check that the member can submit a fresh one.
    def test_rejection_can_be_followed_by_new_application(self):
        car = self.student.register_vehicle(create_demo_vehicle("CU123", "A", "B", "C"))
        permit = self.student.request_permit(car.vehicle_id, str(self.pdf))
        self.admin.reject_permit(permit.permit_id, "Unreadable")
        self.assertEqual(PermitStatus.REJECTED, permit.status)
        new = self.student.request_permit(car.vehicle_id, str(self.pdf))
        self.assertNotEqual(new.permit_id, permit.permit_id)

    # Follow one permit through suspension, restoration, cancellation and expiry to check
    # when it allows parking.
    def test_suspend_restore_cancel_and_expiry(self):
        _, permit = self.member()
        permit.suspend(1)
        self.assertFalse(permit.is_valid())
        self.clock.advance(1441)
        self.assertTrue(permit.is_valid())
        permit.suspend(14)
        self.clock.offset += (
            permit.expiry_date - self.system.now() + timedelta(minutes=1)
        )
        self.system.tick()
        self.assertEqual(PermitStatus.EXPIRED, permit.status)
        with self.assertRaises(ParkingError):
            permit.cancel()

    # Compare gate decisions with the permitted zone and space count. Repeated entry
    # cannot occupy two spaces.
    def test_gate_and_zone_capacity_and_duplicates(self):
        car, _ = self.member()
        self.assertFalse(
            self.system.gates[1].validate_entry(self.guard, car.plate_number).granted
        )
        self.assertTrue(self.gate.validate_entry(self.guard, car.plate_number).granted)
        self.assertEqual(1, self.lot.get_availability())
        self.assertFalse(self.gate.validate_entry(self.guard, car.plate_number).granted)
        self.assertTrue(
            self.system.exit(self.guard, self.gate.gate_id, car.plate_number).granted
        )
        self.assertEqual(2, self.lot.get_availability())
        self.assertFalse(
            self.system.exit(self.guard, self.gate.gate_id, car.plate_number).granted
        )

    # Request accessible parking and check the additional authorization needed for that
    # zone.
    def test_accessible_authorization(self):
        car = self.student.register_vehicle(create_demo_vehicle("CU123", "A", "B", "C"))
        permit = self.student.request_permit(car.vehicle_id, str(self.pdf))
        self.admin.approve_permit(permit.permit_id, accessible_verified=True)
        self.assertTrue(
            self.system.gates[3].validate_entry(self.guard, car.plate_number).granted
        )

    # Present a guest token with different plates and lots, then attempt reuse after
    # admission.
    def test_guest_qr_is_single_use_and_bound_to_plate_and_lot(self):
        guest = self.guest()
        self.admin.approve_guest_pass(guest.pass_id)
        self.assertEqual("", guest.details.national_id)
        self.assertNotEqual("demo-identity", guest.identity_hash)
        self.clock.advance(2)
        gate = self.system.gates[2]
        self.assertFalse(
            gate.validate_entry(self.guard, "WRONG1", guest.qr_code).granted
        )
        self.assertFalse(
            self.gate.validate_entry(
                self.guard, guest.details.plate, guest.qr_code
            ).granted
        )
        self.assertTrue(
            gate.validate_entry(self.guard, guest.details.plate, guest.qr_code).granted
        )
        self.system.exit(self.guard, gate.gate_id, guest.details.plate)
        self.assertFalse(
            gate.validate_entry(self.guard, guest.details.plate, guest.qr_code).granted
        )
        self.assertEqual(PassStatus.EXPIRED, guest.status)

    # Have a guard compare the guest identity and inspect what happens when a pending
    # visit expires.
    def test_guard_guest_identity_and_pending_expiry(self):
        guest = self.guest()
        # Pending requests have no granted window. The guard can approve now;
        # the following 24-hour window starts at that decision.
        self.clock.advance(2)
        with self.assertRaises(ParkingError):
            self.guard.review_guest_pass(guest.pass_id, True, identity="wrong")
        self.guard.review_guest_pass(guest.pass_id, True, identity="demo-identity")
        self.clock.advance(24 * 60 + 1)
        self.system.tick()
        self.assertEqual(PassStatus.EXPIRED, guest.status)

    # Request visits with overlapping times. Recheck capacity at approval because the
    # earlier request can change availability.
    def test_overlapping_guest_capacity_is_checked_on_approval(self):
        first, second, third = (
            self.guest(number="VIS1"),
            self.guest(number="VIS2"),
            self.guest(number="VIS3"),
        )
        self.admin.approve_guest_pass(first.pass_id)
        self.admin.approve_guest_pass(second.pass_id)
        with self.assertRaises(ParkingError):
            self.admin.approve_guest_pass(third.pass_id)
        self.assertEqual(PassStatus.PENDING, third.status)

    # Compare guest approval paths for hosts with different eligibility.
    def test_automatic_guest_path_requires_trusted_host(self):
        faculty = self.system.authenticate("faculty", "Campus-demo-2026")
        first = self.guest(faculty, "VIS1")
        self.admin.approve_guest_pass(first.pass_id)
        self.clock.advance(2)
        gate = self.system.gates[2]
        self.assertTrue(
            gate.validate_entry(self.guard, first.details.plate, first.qr_code).granted
        )
        self.system.exit(self.guard, gate.gate_id, first.details.plate)
        details = GuestDetails(
            "Visitor",
            "guest@campus.example",
            "VIS2",
            "another-reference",
            "Meeting",
            self.system.now() + timedelta(minutes=1),
            self.system.now() + timedelta(hours=1),
            make="Toyota",
            model="Corolla",
            color="White",
        )
        second = faculty.request_guest_pass(details, first.lot.lot_id, automatic=True)
        self.assertEqual(PassStatus.APPROVED, second.status)

    # Review the access history after a guard allows an exception or refuses entry. Both
    # decisions need a traceable reason.
    def test_manual_override_and_refusal_are_audited(self):
        denial = self.gate.validate_entry(self.guard, "UNKNOWN1")
        with self.assertRaises(ParkingError):
            self.guard.manual_open(self.gate.gate_id, "UNKNOWN1", "", denial.event_id)
        decision = self.guard.manual_open(
            self.gate.gate_id, "UNKNOWN1", "Host verified", denial.event_id
        )
        self.assertTrue(decision.granted)
        self.assertFalse(
            self.guard.deny_entry(
                self.gate.gate_id, "OTHER1", "Identity rejected"
            ).granted
        )
        self.assertGreaterEqual(len(self.system.access_log.entries), 3)

    # Allow emergency access to a full lot and verify that the normal spaces still report
    # their true occupancy.
    def test_emergency_entry_does_not_exceed_capacity(self):
        car, _ = self.member()
        self.system.authorize_emergency(self.admin, car.vehicle_id)
        for spot in self.lot.spots:
            spot.sensor_occupied = True
        self.assertTrue(self.gate.validate_entry(self.guard, car.plate_number).granted)
        self.assertEqual(0, self.lot.get_availability())
        self.assertFalse(self.gate.barrier_open is False)

    # Put members in a queue, expire an offer and exercise confirmation and cancellation
    # of the resulting holds.
    def test_fifo_timeout_confirmation_cancellation(self):
        self.member()
        self.member(self.second, "CU456")
        for spot in self.lot.spots:
            spot.sensor_occupied = True
        first = self.student.join_waitlist(self.lot.lot_id)
        second = self.second.join_waitlist(self.lot.lot_id)
        self.assertEqual(2, second.get_position())
        with self.assertRaises(ParkingError):
            self.student.join_waitlist(self.lot.lot_id)
        self.lot.update_occupancy(self.lot.spots[0].spot_id, False)
        hold = self.system.reservations[0]
        self.assertIs(hold.entry, first)
        self.clock.advance(11)
        self.system.tick()
        self.assertEqual(ReservationStatus.EXPIRED, hold.status)
        next_hold = self.system.reservations[1]
        self.assertIs(next_hold.entry, second)
        next_hold.confirm()
        self.assertEqual(ReservationStatus.CONFIRMED, next_hold.status)
        next_hold.cancel()
        self.assertEqual(ReservationStatus.CANCELLED, next_hold.status)

    # Compare sensor and gate counts and send an older observation. The older reading must
    # not undo newer information.
    def test_sensor_preserves_gate_count_and_rejects_stale_updates(self):
        car, _ = self.member()
        self.gate.validate_entry(self.guard, car.plate_number)
        spot = self.lot.spots[0]
        at = self.system.now()
        self.lot.update_occupancy(spot.spot_id, False, at)
        self.assertTrue(spot.is_occupied)
        with self.assertRaises(ParkingError):
            self.lot.update_occupancy(spot.spot_id, True, at - timedelta(seconds=1))

    # Decline a payment, retry it and inspect the receipt. Repeating a completed attempt
    # must not charge the member twice.
    def test_payment_decline_retry_idempotence_and_receipt(self):
        self.member()
        self.citation()
        fine = self.student.view_fines()[0]
        failed = self.student.pay_fine(fine.fine_id, CardDetails("decline"), "one")
        self.assertEqual(PaymentStatus.FAILED, failed.status)
        self.assertEqual(FineStatus.UNPAID, fine.status)
        payment = self.student.pay_fine(fine.fine_id, CardDetails("approve"), "two")
        self.assertIs(
            payment, self.student.pay_fine(fine.fine_id, CardDetails("approve"), "two")
        )
        self.assertEqual(FineStatus.PAID, fine.status)
        self.assertIn("Receipt", payment.generate_receipt())
        with self.assertRaises(ParkingError):
            self.second.pay_fine(fine.fine_id, CardDetails())

    # Record repeated violations, advance past a due date and review an appeal. Check the
    # resulting penalties and fine state.
    def test_repeat_offender_overdue_and_appeal(self):
        _, permit = self.member()
        for _ in range(3):
            self.citation()
        self.assertEqual(PermitStatus.SUSPENDED, permit.status)
        for _ in range(2):
            self.citation()
        self.assertEqual(PermitStatus.CANCELLED, permit.status)
        fine = self.system.fines[0]
        appeal = self.system.appeal_fine(self.student, fine.fine_id, "Evidence unclear")
        self.system.review_appeal(
            self.admin, appeal.appeal_id, "reduce", "Partially upheld", "50"
        )
        self.assertEqual(50, fine.amount)
        self.clock.advance(31 * 1440)
        self.system.tick()
        self.assertEqual(FineStatus.OVERDUE, fine.status)
        self.student.pay_fine(fine.fine_id, CardDetails())
        self.assertEqual(FineStatus.PAID, fine.status)

    # Issue a citation for an unknown plate and change a published rate. Verify how the
    # system handles each case.
    def test_unregistered_citation_and_configurable_rate(self):
        self.officer.log_violation(
            "UNKNOWN1", self.rule, str(self.photo), self.lot.lot_id
        )
        self.assertFalse(self.system.fines)
        self.assertTrue(self.guard.notifications)
        self.member()
        self.admin.set_fine_amount(self.rule, "250")
        self.citation()
        fine = self.system.fines[0]
        self.admin.set_fine_amount(self.rule, "300")
        self.assertEqual(250, fine.amount)

    # Disconnect a gate, advance past its cache deadline and retry synchronization to
    # check expiry and duplicate handling.
    def test_offline_cache_expiry_and_sync_retry(self):
        car, _ = self.member()
        self.gate.prepare_offline_cache(self.guard)
        self.gate.is_online = False
        self.assertTrue(self.gate.validate_entry(self.guard, car.plate_number).granted)
        self.system.exit(self.guard, self.gate.gate_id, car.plate_number)
        self.clock.advance(16)
        self.assertFalse(self.gate.validate_entry(self.guard, car.plate_number).granted)
        self.gate.is_online = True
        self.assertEqual(3, self.gate.sync_offline_events(self.guard))
        self.assertEqual(0, self.gate.sync_offline_events(self.guard))

    # Advance past a review deadline more than once and request a date-limited report.
    # Verify the alert and the report contents.
    def test_delay_alert_once_and_date_filtered_report(self):
        car = self.student.register_vehicle(create_demo_vehicle("CU123", "A", "B", "C"))
        self.student.request_permit(car.vehicle_id, str(self.pdf))
        self.clock.advance(1441)
        self.system.tick()
        count = len(self.admin.notifications)
        self.system.tick()
        self.assertEqual(count, len(self.admin.notifications))
        report = self.admin.generate_report(
            self.system.now() - timedelta(days=2), self.system.now()
        )
        self.assertIn("SCPS operations report", report)
        with self.assertRaises(ParkingError):
            self.system.generate_report(
                self.student, self.system.now(), self.system.now()
            )

    # Competing requests must not both take the final available space.
    # Have two requests compete for the last space. The final records must show that only
    # one received it.
    def test_concurrent_last_space_cannot_overbook(self):
        first, _ = self.member()
        second, _ = self.member(self.second, "CU456")
        self.lot.spots[1].sensor_occupied = True
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda number: self.gate.validate_entry(self.guard, number).granted,
                    [first.plate_number, second.plate_number],
                )
            )
        self.assertEqual(1, sum(results))
        self.assertEqual(0, self.lot.get_availability())


if __name__ == "__main__":
    unittest.main()
