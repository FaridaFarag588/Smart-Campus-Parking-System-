# Each AT number matches a case in the original acceptance plan. Read one test at a time: it
# arranges the starting records, performs a user action, then checks what the user or the saved
# records should show.

"""The 23 acceptance plans from the original Phase 2 report."""

from scps.demo import create_demo_vehicle

from datetime import timedelta
from dataclasses import replace
from pathlib import Path
import unittest

import bundled_qr_test_setup
from scps import *
from scps.scenarios import Scenario
from scps.storage import ProgramStore


# AT numbers correspond to the original Phase 2 acceptance plan.
class Phase2AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.c = Scenario(self.id())
        # Remove this case’s temporary campus after the check so its records cannot affect
        # another case.
        self.addCleanup(self.c.directory.cleanup)
        self.s = self.c.system

    def enter(self, number, gate=None):
        gate = gate or self.c.gate
        self.s.current_user = self.c.guard
        self.c.guard.assigned_gate_id = gate.gateId
        return gate.validateEntry(number)

    def setup_fine(self):
        self.c.member()
        self.c.citation()
        return self.s.fines[0]

    # Create Sara's first profile and car. Reopen the saved file to check that both
    # records still belong together.
    def test_AT_01_register_sara_and_vehicle(self):
        user, new = self.s.login_sso("20255078", "Campus-demo-2026")
        self.assertTrue(new)
        vehicle = create_demo_vehicle("أ ب ج 1234", "Toyota", "Corolla", "White")
        self.assertTrue(user.register("Sara Ahmed Ali", "20255078", vehicle))
        self.assertIn(user, self.s.users)
        self.assertIn(vehicle, self.s.vehicles)
        self.assertTrue(
            any(n.message == "Registration Successful" for n in user.notifications)
        )
        # Save to the temporary test folder and reopen the file. This checks what survives a
        # restart, beyond what the current screen can display.
        store = ProgramStore(self.c.root / "state.json")
        store.save(self.s, self.c.clock)
        restored, _ = store.load()
        sara = next(u for u in restored.users if u.universityId == "20255078")
        self.assertEqual("Sara Ahmed Ali", sara.fullName)
        self.assertEqual(vehicle.plateNumber, sara.vehicles[0].plateNumber)

    # Submit invalid registration details and compare the record count before and after
    # rejection.
    def test_AT_02_invalid_registration_saves_nothing(self):
        count = len(self.s.users)
        with self.assertRaises(ParkingError):
            create_demo_vehicle("", "Toyota", "Corolla", "White")
        with self.assertRaises(ParkingError):
            self.s.login_sso("99999999", "wrong")
        self.assertEqual(count, len(self.s.users))
        self.assertFalse(self.s.vehicles)

    # Submit a license and inspect the pending application and the message sent to its
    # owner.
    def test_AT_03_license_is_saved_pending_with_review_message(self):
        self.s.upload_directory = str(self.c.root / "uploads")
        self.c.pdf.write_bytes(b"%PDF-1.7" + b" " * (1024 * 1024 - 8))
        car, permit = self.c.member(approved=False)
        self.assertEqual(PermitStatus.PENDING_VERIFICATION, permit.status)
        self.assertNotEqual(str(self.c.pdf), permit.document_ref)
        self.assertTrue(permit.getDocument().is_file())
        self.assertIn(
            "Your request has been received and will be reviewed within 24 hours.",
            [n.message for n in self.c.student.notifications],
        )

    # Try an absent or unsuitable document. The application must stop before a permit
    # is issued.
    def test_AT_04_missing_or_executable_document_is_blocked(self):
        car = create_demo_vehicle("CU123", "A", "B", "C")
        self.c.student.register(
            self.c.student.fullName, self.c.student.universityId, car
        )
        bad = self.c.root / "program.exe"
        bad.write_bytes(b"MZ executable")
        for document in ("", str(bad)):
            with self.assertRaises(ParkingError):
                self.c.student.requestPermit(car.vehicleId, document)
        self.assertFalse(self.s.permits)

    # Review pending applications through both decisions and inspect their resulting
    # statuses.
    def test_AT_05_approve_or_reject_pending_permit(self):
        _, permit = self.c.member(approved=False)
        self.assertFalse(permit.isValid())
        self.assertFalse(permit.qrCode)
        self.c.admin.approvePermit(permit.permitId)
        self.assertTrue(permit.isValid())
        self.assertTrue(permit.qrCode)
        _, rejected = self.c.member(self.c.student2, "CU456", False)
        self.c.admin.rejectPermit(rejected.permitId, "Unclear document")
        self.assertEqual(PermitStatus.REJECTED, rejected.status)
        self.assertEqual("Unclear document", rejected.reason)
        self.assertFalse(rejected.qrCode)

    # Admit one vehicle to a fifty-space lot. The published count should fall to forty-
    # nine.
    def test_AT_06_fifty_spaces_become_forty_nine_live(self):
        lot = self.s.add_lot("Lot A", ZoneType.STUDENT, 50)
        gate = self.s.gates[-1]
        car, _ = self.c.member()
        received = []
        self.s.subscribe_availability(received.append)
        self.assertEqual(50, lot.getAvailability())
        self.assertTrue(self.enter(car.plateNumber, gate).granted)
        self.assertEqual(49, lot.getAvailability())
        self.assertEqual((lot.lotId, 49), received[-1][1:])

    # Let the vehicle leave and check that the published free count returns to fifty.
    def test_AT_07_exit_restores_fifty_live_spaces(self):
        lot = self.s.add_lot("Lot A", ZoneType.STUDENT, 50)
        gate = self.s.gates[-1]
        car, _ = self.c.member()
        self.enter(car.plateNumber, gate)
        self.assertEqual(49, lot.getAvailability())
        received = []
        self.s.subscribe_availability(received.append)
        self.s.exit(self.c.guard, gate.gateId, car.plateNumber)
        self.assertEqual(50, lot.getAvailability())
        self.assertEqual(50, received[-1][2])

    # Attempt to use the last available space twice. Capacity must never become
    # negative.
    def test_AT_08_last_space_cannot_go_negative(self):
        first, _ = self.c.member()
        second, _ = self.c.member(self.c.student2, "CU456")
        self.c.lot.spots[1].occupy()
        self.assertEqual(1, self.c.lot.availableSpaces)
        self.assertTrue(self.enter(first.plateNumber).granted)
        self.assertFalse(self.enter(second.plateNumber).granted)
        self.assertTrue(self.c.lot.isFull())
        self.assertEqual(0, self.c.lot.availableSpaces)

    # Present a valid car and inspect both the open barrier and the access history.
    def test_AT_09_valid_car_opens_barrier_and_logs_gate(self):
        car, _ = self.c.member()
        result = self.enter(car.plateNumber)
        self.assertTrue(result.granted)
        self.assertTrue(self.c.gate.barrier_open)
        event = self.s.access_log.entries[-1]
        self.assertEqual(car.plateNumber, event.plateNumber)
        self.assertEqual(self.c.gate.gateId, event.gate_id)
        self.assertIsNotNone(event.timestamp)

    # Present an unknown or expired vehicle. The barrier should stay closed and the
    # guard should receive the reason.
    def test_AT_10_unknown_or_expired_car_stays_closed_and_alerts_guard(self):
        self.assertFalse(self.enter("UNREGISTERED1").granted)
        car, permit = self.c.member()
        self.c.clock.offset += permit.expiryDate - self.s.now() + timedelta(seconds=1)
        self.assertFalse(self.enter(car.plateNumber).granted)
        self.assertFalse(self.c.gate.barrier_open)
        self.assertTrue(
            any(
                "Manual review required" in n.message
                for n in self.c.guard.notifications
            )
        )
        self.assertTrue(
            any(e.event_type == "ENTRY_DENIED" for e in self.s.access_log.entries)
        )

    # Approval reserves the requested four-hour window for a future visit.
    def test_AT_11_tomorrow_visitor_window_is_reserved_after_approval(self):
        lot = self.s.add_lot("Lot V", ZoneType.VISITOR, 10)
        start = (self.s.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        details = GuestDetails(
            "Visitor",
            "visitor@campus.example",
            "VIS123",
            "demo-national-id",
            "Research meeting",
            start,
            start + timedelta(hours=4),
            lot.lotId,
            False,
            "Toyota",
            "Corolla",
            "White",
        )
        guest = self.c.student.requestGuestPass(details)
        self.assertEqual(PassStatus.PENDING, guest.status)
        self.assertIsNone(guest.spot)
        self.c.admin.approveGuestPass(guest.passId)
        self.assertEqual(PassStatus.APPROVED, guest.status)
        self.assertEqual(timedelta(hours=4), guest.details.valid_to - guest.details.valid_from)
        self.assertIsNotNone(guest.spot)
        self.assertTrue(guest.qrCode)
        self.assertTrue(
            any(
                n.qr_code == guest.qrCode and n.attachments
                for n in guest.notifications
                if isinstance(n, EmailNotification)
            )
        )
        self.assertTrue(
            any(
                n.qr_code == guest.qrCode
                for n in self.c.student.notifications
                if isinstance(n, EmailNotification)
            )
        )

    # Try incomplete guest identification and a rejected request. Neither should
    # consume a space.
    def test_AT_12_missing_identity_or_rejection_allocates_nothing(self):
        now = self.s.now()
        details = GuestDetails(
            "Visitor",
            "visitor@campus.example",
            "VIS123",
            "",
            "Research",
            now + timedelta(hours=1),
            now + timedelta(hours=2),
            self.s.lots[2].lotId,
            False,
            "Toyota",
            "Corolla",
            "White",
        )
        before = len(self.s.outbox)
        with self.assertRaises(ParkingError):
            self.c.student.requestGuestPass(details)
        self.assertFalse(self.s.guest_passes)
        self.assertEqual(before, len(self.s.outbox))
        guest = self.c.student.requestGuestPass(
            replace(details, national_id="fictional-id")
        )
        self.c.admin.rejectGuestPass(guest.passId, "Sponsor unavailable")
        self.assertEqual(PassStatus.REJECTED, guest.status)
        self.assertFalse(guest.qrCode)
        self.assertIsNone(guest.spot)
        self.assertTrue(
            any(
                "Sponsor unavailable" in n.message for n in self.c.student.notifications
            )
        )

    # Record a citation with a photo. Check that an unpaid fine and its notification
    # reach the owner.
    def test_AT_13_photo_citation_creates_unpaid_fine_and_email(self):
        fine = self.setup_fine()
        self.assertEqual(1, len(self.s.violations))
        self.assertEqual(FineStatus.UNPAID, fine.status)
        self.assertEqual(200, fine.amount)
        self.assertIs(fine.owner, self.c.student)
        self.assertTrue(any("Citation" in n.message for n in self.s.outbox))

    # Omit required evidence or the violation type. No citation should be created.
    def test_AT_14_missing_photo_or_type_creates_no_citation(self):
        self.c.member()
        before = len(self.s.outbox)
        for rule, photo in ((self.s.violation_types[0], ""), (None, self.c.photo)):
            with self.assertRaises(ParkingError):
                self.c.officer.logViolation("CU123", rule, photo)
        self.assertFalse(self.s.violations)
        self.assertFalse(self.s.fines)
        self.assertEqual(before, len(self.s.outbox))

    # Sign in with a returning campus identity and verify that it opens its existing
    # profile.
    def test_AT_15_returning_sso_user_gets_own_profile(self):
        car, permit = self.c.member()
        self.c.student.logout()
        user, new = self.s.login_sso("student", "Campus-demo-2026")
        self.assertFalse(new)
        self.assertIs(user, self.c.student)
        self.assertEqual([car], user.vehicles)
        self.assertIs(permit, user.viewPermitStatus())

    # Sign in with a recognized university identity that still needs a local parking
    # profile.
    def test_AT_16_unregistered_sso_identity_requires_registration(self):
        user, new = self.s.login_sso("20255078", "Campus-demo-2026")
        self.assertTrue(new)
        self.assertNotIn(user, self.s.users)
        with self.assertRaises(ParkingError):
            user.joinWaitlist(self.c.lot.lotId)

    # Register the backup car and confirm it starts inactive.
    def test_AT_17_backup_vehicle_remains_inactive(self):
        car, _ = self.c.member()
        backup = create_demo_vehicle("BACK1", "A", "B", "C")
        self.c.student.registerVehicle(backup)
        self.assertEqual(2, len(self.c.student.vehicles))
        self.assertTrue(car.isActive)
        self.assertFalse(backup.isActive)

    # Attempt to register a third vehicle and check that it was not kept.
    def test_AT_18_third_vehicle_is_not_saved(self):
        self.c.member()
        self.c.student.registerVehicle(create_demo_vehicle("BACK1", "A", "B", "C"))
        with self.assertRaises(ParkingError):
            self.c.student.registerVehicle(create_demo_vehicle("THIRD1", "A", "B", "C"))
        self.assertEqual(2, len(self.c.student.vehicles))

    # Switch to the backup car and compare gate decisions for the two plates.
    def test_AT_19_only_selected_backup_enters(self):
        car, _ = self.c.member()
        backup = create_demo_vehicle("BACK1", "A", "B", "C")
        self.c.student.registerVehicle(backup)
        self.s.submit_license(self.c.student, backup.vehicleId, self.c.pdf,
                              backup.license_expires_at)
        self.s.review_license(self.c.admin, backup.vehicleId, True)
        self.c.student.switchActiveVehicle(backup.vehicleId)
        self.assertTrue(backup.isActive)
        self.assertFalse(car.isActive)
        self.assertTrue(self.enter(backup.plateNumber).granted)
        self.assertFalse(self.enter(car.plateNumber).granted)

    # Pay the recorded balance and inspect the amount and receipt for the successful
    # transaction.
    def test_AT_20_verified_payment_uses_server_amount_and_sends_receipt(self):
        fine = self.setup_fine()
        payment = self.c.student.payFine(
            fine.fineId, CardDetails("approve", "approved")
        )
        self.assertEqual(200, payment.amount)
        self.assertEqual(FineStatus.PAID, fine.status)
        self.assertTrue(
            any("Receipt" in n.message and "200" in n.message for n in self.s.outbox)
        )

    # Decline the payment and verify that neither the amount owed nor the fine status
    # changes.
    def test_AT_21_decline_leaves_amount_and_status_unchanged(self):
        fine = self.setup_fine()
        before = len(self.s.outbox)
        payment = self.c.student.payFine(
            fine.fineId, CardDetails("decline", "declined")
        )
        self.assertEqual(PaymentStatus.FAILED, payment.status)
        self.assertEqual(FineStatus.UNPAID, fine.status)
        self.assertEqual(200, fine.amount)
        self.assertEqual(before, len(self.s.outbox))

    # Join the waiting list for a full lot and check the position assigned to the first
    # member.
    def test_AT_22_full_lot_queue_starts_at_one(self):
        self.c.member()
        for spot in self.c.lot.spots:
            spot.occupy()
        entry = self.c.student.joinWaitlist(self.c.lot.lotId)
        self.assertEqual(1, entry.getPosition())
        self.assertTrue(
            any("joined" in n.message for n in self.c.student.notifications)
        )

    # Free one space with several members waiting. Only the first person should receive
    # that offer.
    def test_AT_23_only_first_queued_member_receives_space_alert(self):
        self.c.member()
        self.c.member(self.c.student2, "CU456")
        for spot in self.c.lot.spots:
            spot.occupy()
        first = self.c.student.joinWaitlist(self.c.lot.lotId)
        second = self.c.student2.joinWaitlist(self.c.lot.lotId)
        before = len(self.c.student2.notifications)
        self.c.lot.updateOccupancy(self.c.lot.spots[0].spotId, False)
        self.assertIs(self.s.reservations[0].entry, first)
        self.assertEqual(1, second.getPosition())
        self.assertEqual(before, len(self.c.student2.notifications))
        self.assertTrue(
            any(
                "A space is available" in n.message
                for n in self.c.student.notifications
            )
        )


if __name__ == "__main__":
    unittest.main()
