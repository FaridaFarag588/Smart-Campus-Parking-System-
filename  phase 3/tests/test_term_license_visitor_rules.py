"""Checks for the term, license and visitor rules agreed for this delivery."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase

import bundled_qr_test_setup
from scps import Vehicle, GuestDetails, PermitStatus, PassStatus, ParkingError
from scps.campus_rules import CAIRO
from scps.scenarios import Scenario
from scps.storage import ProgramStore


class TermLicenseVisitorRulesTests(TestCase):
    def setUp(self):
        self.c = Scenario(self.id())
        self.addCleanup(self.c.directory.cleanup)
        self.s = self.c.system

    def at(self, value):
        self.c.clock.offset += value - self.s.now()

    def licensed(self):
        car = Vehicle("NEW123", "Toyota", "Corolla", "Blue")
        self.c.student.register_vehicle(car)
        self.s.submit_license(self.c.student, car.vehicle_id, self.c.pdf,
                              self.s.now() + timedelta(days=500))
        return car

    def approved_member(self):
        car = self.licensed()
        permit = self.c.student.request_permit(car.vehicle_id, "")
        self.c.admin.approvePermit(permit.permit_id)
        return car, permit

    def guest(self):
        guest = self.c.guest()
        self.c.admin.approveGuestPass(guest.pass_id)
        self.at(guest.details.valid_from)
        return guest, self.s.gates[2]

    def test_license_upload_needs_future_expiry_and_review(self):
        car = Vehicle("NEW123", "Toyota", "Corolla", "Blue")
        self.c.student.register_vehicle(car)
        with self.assertRaises(ParkingError):
            self.s.submit_license(self.c.student, car.vehicle_id, self.c.pdf, None)
        self.s.submit_license(self.c.student, car.vehicle_id, self.c.pdf,
                              self.s.now() + timedelta(days=5))
        self.assertFalse(self.s.license_valid(car, self.s.now()))
        self.s.review_license(self.c.admin, car.vehicle_id, True)
        self.assertTrue(self.s.license_valid(car, self.s.now()))

    def test_issued_permit_remains_valid_until_its_documented_expiry(self):
        car, permit = self.approved_member()
        car.license_expires_at = self.s.now() - timedelta(seconds=1)
        self.assertTrue(permit.isValid())
        self.assertTrue(self.c.gate.validate_entry(self.c.guard, car.plate_number).granted)

    def test_backup_car_uses_issued_permit_without_an_extra_document_workflow(self):
        car, permit = self.approved_member()
        backup = Vehicle("BACK123", "Toyota", "Corolla", "White")
        self.c.student.registerVehicle(backup)
        self.c.student.switchActiveVehicle(backup.vehicleId)
        self.assertTrue(self.c.gate.validate_entry(self.c.guard, backup.plateNumber).granted)
        self.assertFalse(self.c.gate.validate_entry(self.c.guard, car.plateNumber).granted)

    def test_license_survives_term_and_is_reused_for_new_approval(self):
        car, permit = self.approved_member()
        original_path = car.license_ref
        self.at(permit.expiry_date)
        self.assertFalse(permit.isValid())
        next_permit = self.c.student.request_permit(car.vehicle_id, "")
        self.assertEqual(PermitStatus.PENDING_VERIFICATION, next_permit.status)
        self.assertFalse(next_permit.isValid())
        # This is July: summer enrollment is a separate document.
        self.s.submit_summer_proof(self.c.student, next_permit.permit_id, self.c.pdf)
        self.c.admin.approvePermit(next_permit.permit_id)
        self.assertEqual(original_path, car.license_ref)
        self.assertTrue(next_permit.isValid())

    def test_summer_approval_requires_only_the_documented_license(self):
        self.at(datetime(2027, 7, 15, tzinfo=CAIRO))
        car = self.licensed()
        permit = self.c.student.request_permit(car.vehicle_id, "")
        self.c.admin.approvePermit(permit.permit_id)
        self.assertEqual(datetime(2027, 9, 1, tzinfo=CAIRO), permit.expiry_date)

    def test_unreviewed_application_cannot_cross_into_next_term(self):
        car = self.licensed()
        permit = self.c.student.request_permit(car.vehicle_id, "")
        self.at(permit.expiry_date)
        with self.assertRaises(ParkingError):
            self.c.admin.approvePermit(permit.permit_id)
        fresh = self.c.student.request_permit(car.vehicle_id, "")
        self.assertIsNot(fresh, permit)

    def test_guest_window_ends_before_delayed_approval(self):
        guest = self.c.guest()
        self.c.clock.advance(2 * 24 * 60)
        self.s.tick()
        self.assertEqual(PassStatus.PENDING, guest.status)
        with self.assertRaises(ParkingError):
            self.c.admin.approveGuestPass(guest.pass_id)
        self.assertEqual(PassStatus.PENDING, guest.status)

    def test_guest_exit_ends_pass_and_prevents_reuse(self):
        guest, gate = self.guest()
        self.assertTrue(gate.validate_entry(self.c.guard, guest.details.plate, guest.qr_code).granted)
        self.assertIsNotNone(guest.entered_at)
        self.assertTrue(self.s.exit(self.c.guard, gate.gate_id, guest.details.plate).granted)
        self.assertIsNotNone(guest.exited_at)
        self.assertFalse(guest.isValid(self.s.now()))
        self.assertFalse(gate.validate_entry(self.c.guard, guest.details.plate, guest.qr_code).granted)
        self.assertEqual([], self.s.fines)

    def test_guest_expiry_does_not_invent_an_automatic_fine(self):
        guest, gate = self.guest()
        self.assertTrue(gate.validate_entry(self.c.guard, guest.details.plate, guest.qr_code).granted)
        self.at(guest.details.valid_to)
        self.s.tick()
        self.assertEqual([], self.s.fines)
        self.assertTrue(self.s.exit(self.c.guard, gate.gate_id, guest.details.plate).granted)

    def test_documented_permit_api_accepts_license_without_separate_expiry(self):
        car = Vehicle("DOC123", "Toyota", "Corolla", "White")
        self.c.student.register_vehicle(car)
        permit = self.c.student.requestPermit(car.vehicleId, self.c.pdf)
        self.assertEqual(PermitStatus.PENDING_VERIFICATION, permit.status)
        self.c.admin.approvePermit(permit.permitId)
        self.assertTrue(permit.isValid())

    def test_unused_guest_expires_without_fine(self):
        guest, _ = self.guest()
        self.at(guest.details.valid_to)
        self.s.tick()
        self.assertEqual(PassStatus.EXPIRED, guest.status)
        self.assertEqual([], self.s.fines)

    def test_exit_before_deadline_prevents_later_fine(self):
        guest, gate = self.guest()
        gate.validate_entry(self.c.guard, guest.details.plate, guest.qr_code)
        self.s.exit(self.c.guard, gate.gate_id, guest.details.plate)
        self.at(guest.details.valid_to)
        self.s.tick()
        self.assertEqual([], self.s.fines)

    def test_offline_cache_uses_issued_permit_expiry(self):
        car, permit = self.approved_member()
        self.c.gate.prepare_offline_cache(self.c.guard)
        self.assertEqual(permit.expiry_date, self.c.gate.cached_permits[car.plate_number])

    def test_term_boundaries_are_cairo_midnight(self):
        for current, end in ((datetime(2027,1,15,tzinfo=CAIRO), datetime(2027,2,1,tzinfo=CAIRO)),
                             (datetime(2027,5,15,tzinfo=CAIRO), datetime(2027,7,1,tzinfo=CAIRO)),
                             (datetime(2027,8,15,tzinfo=CAIRO), datetime(2027,9,1,tzinfo=CAIRO))):
            self.at(current)
            self.assertEqual(end, self.s.semester_end())

    def test_license_review_is_admin_only_and_expired_permit_stays_expired(self):
        car, permit = self.approved_member()
        self.at(permit.expiry_date)
        self.s.submit_license(self.c.student, car.vehicle_id, self.c.pdf,
                              self.s.now() + timedelta(days=500))
        with self.assertRaises(ParkingError):
            self.s.review_license(self.c.guard, car.vehicle_id, True)
        self.s.review_license(self.c.admin, car.vehicle_id, True)
        self.assertFalse(permit.isValid())
        self.assertEqual(PermitStatus.EXPIRED, permit.status)

    def test_optional_license_update_does_not_revoke_issued_permit(self):
        car, permit = self.approved_member()
        self.c.gate.prepare_offline_cache(self.c.guard)
        self.s.submit_license(self.c.student, car.vehicle_id, self.c.pdf,
                              self.s.now() + timedelta(days=500))
        self.assertTrue(permit.isValid())
        self.assertIn(car.plate_number, self.c.gate.cached_permits)

    def test_host_remains_liable_for_guest_violation_after_visit_window(self):
        from scps import ViolationType
        guest, gate = self.guest()
        gate.validate_entry(self.c.guard, guest.details.plate, guest.qr_code)
        self.at(guest.details.valid_to + timedelta(minutes=1))
        violation = self.s.log_violation(self.c.officer, guest.details.plate,
                                        self.s.violation_types[0], self.c.photo, guest.lot.lot_id)
        self.assertIs(guest.host, violation.owner)
        self.assertIs(guest.host, self.s.fines[-1].owner)
