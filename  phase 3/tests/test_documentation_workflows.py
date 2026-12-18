"""Regressions for elicitation workflows and original acceptance-plan edge cases."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest
from unittest.mock import patch

import bundled_qr_test_setup
from scps import GuestUser, ParkingError, PassStatus
from scps.console_view import registration_form
from scps.scenarios import Scenario
from scps.storage import ProgramStore


class DocumentationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.c = Scenario(self.id())
        self.addCleanup(self.c.directory.cleanup)
        self.s = self.c.system

    def test_permit_qr_fallback_obeys_active_vehicle_and_zone(self):
        car, permit = self.c.member()
        decision = self.c.gate.validate_entry(self.c.guard, car.plate_number, permit.qr_code)
        self.assertTrue(decision.granted)
        self.assertIn("QR", decision.reason)
        self.s.exit(self.c.guard, self.c.gate.gate_id, car.plate_number)
        self.assertFalse(self.c.gate.validate_entry(self.c.guard, car.plate_number, "wrong").granted)
        visitor_gate = self.s.gates[2]
        self.assertFalse(visitor_gate.validate_entry(self.c.guard, car.plate_number, permit.qr_code).granted)

    def test_manual_correction_has_old_new_reason_time_and_employee(self):
        car, _ = self.c.member()
        self.c.gate.validate_entry(self.c.guard, car.plate_number)
        spot = next(s for s in self.c.lot.spots if s.occupied_plate == car.plate_number)
        self.s.correct_occupancy(self.c.guard, self.c.lot.lot_id, spot.spot_id, False, "Verified departure")
        entry = self.s.access_log.entries[-1]
        self.assertEqual("OCCUPANCY_CORRECTED", entry.event_type)
        self.assertIn("True -> False", entry.reason)
        self.assertIn("Verified departure", entry.reason)
        self.assertEqual(self.c.guard.user_id, entry.actor_id)
        self.assertLessEqual(entry.timestamp, self.s.now())
        self.assertLess(self.s.now() - entry.timestamp, timedelta(seconds=1))
        self.assertFalse(self.s.is_inside(car.plate_number))
        with self.assertRaises(ParkingError):
            self.s.correct_occupancy(self.c.student, self.c.lot.lot_id, spot.spot_id, True, "Unauthorized")
        with self.assertRaises(ParkingError):
            self.s.correct_occupancy(self.c.guard, self.c.lot.lot_id, spot.spot_id, True, "")
        self.assertFalse(spot.is_occupied)

    def test_temporary_guest_can_submit_and_reopen_own_visit(self):
        account = self.s.register_guest_account("Visitor", "visitor@example.com", "visitor-demo")
        template = self.c.guest()
        details = replace(template.details, national_id="identity", plate="VIS456")
        guest = self.s.submit_guest_visit(account, self.c.student.email, details, template.lot.lot_id)
        self.assertEqual(PassStatus.PENDING, guest.status)
        self.assertIs(guest.account, account)
        self.assertEqual(account.email, guest.details.email)
        self.c.admin.approveGuestPass(guest.pass_id)
        self.assertTrue(guest.qr_code)
        store = ProgramStore(self.c.root / "state.json")
        store.save(self.s, self.c.clock)
        restored, _ = store.load()
        account = restored.authenticate(account.university_id, "visitor-demo")
        self.assertIsInstance(account, GuestUser)
        restored_guest = restored.find(restored.guest_passes, guest.pass_id, "pass_id")
        self.assertIs(account, restored_guest.account)
        self.assertTrue(any(n.qr_code for n in restored_guest.notifications if hasattr(n, "qr_code")))
        with self.assertRaises(ParkingError):
            restored.review_guest(account, template.pass_id, True)

    def test_gate_record_correction_preserves_audit_trail(self):
        denial = self.c.gate.validate_entry(self.c.guard, "WRONG123")
        entry = self.s.find(self.s.access_log.entries, denial.event_id, "log_id")
        self.s.correct_gate_record(self.c.guard, entry.log_id, "RIGHT123", "Camera text corrected")
        self.assertEqual("RIGHT123", entry.plate_number)
        amendment = self.s.access_log.entries[-1]
        self.assertEqual("GATE_RECORD_CORRECTED", amendment.event_type)
        self.assertIn("WRONG123 -> RIGHT123", amendment.reason)
        self.assertIn(entry.log_id, amendment.reason)
        self.assertEqual(self.c.guard.user_id, amendment.actor_id)

    def test_expired_guest_account_cannot_submit_or_authenticate(self):
        account = self.s.register_guest_account("Visitor", "visitor@example.com", "visitor-demo")
        self.c.clock.advance(24 * 60)
        with self.assertRaises(ParkingError):
            self.s.authenticate(account.university_id, "visitor-demo")
        with self.assertRaises(ParkingError):
            self.s.authorized(account, GuestUser)

    def test_expired_visit_is_rejected_before_saving(self):
        guest = self.c.guest()
        details = replace(guest.details, national_id="identity", plate="OLD123",
                          valid_from=self.s.now() - timedelta(hours=2),
                          valid_to=self.s.now() - timedelta(hours=1))
        before = len(self.s.guest_passes)
        with self.assertRaises(ParkingError):
            self.c.student.request_guest_pass(details, guest.lot.lot_id)
        self.assertEqual(before, len(self.s.guest_passes))

    def test_future_visit_publishes_live_count_at_start_and_expiry(self):
        guest = self.c.guest(approved=True)
        events = []
        self.s.subscribe_availability(events.append)
        self.c.clock.offset += guest.details.valid_from - self.s.now()
        self.s.tick()
        self.assertEqual(1, events[-1][2])
        self.c.clock.offset += guest.details.valid_to - self.s.now()
        self.s.tick()
        self.assertEqual(2, events[-1][2])

    def test_executable_extension_is_rejected_even_with_a_pdf_header(self):
        from scps.uploads import validate_file
        executable = self.c.root / "license.exe"
        executable.write_bytes(self.c.pdf.read_bytes())
        with self.assertRaises(ParkingError):
            validate_file(executable)

    def test_documented_permit_renewal_can_resubmit_the_same_file_next_term(self):
        from scps import Vehicle
        car = Vehicle("RENEW123", "Toyota", "Corolla", "White")
        self.c.student.registerVehicle(car)
        first = self.c.student.requestPermit(car.vehicle_id, self.c.pdf)
        self.c.admin.approvePermit(first.permit_id)
        self.c.clock.offset += first.expiry_date - self.s.now()
        renewed = self.c.student.requestPermit(car.vehicle_id, self.c.pdf)
        self.c.admin.approvePermit(renewed.permit_id)
        self.assertTrue(renewed.isValid())
        self.assertGreater(renewed.expiry_date, first.expiry_date)

    def test_registration_retains_valid_fields_when_correcting_missing_plate(self):
        draft = {}
        with patch("builtins.input", side_effect=["Sara", "", "Toyota", "Corolla", "White"]):
            with self.assertRaises(ParkingError):
                registration_form(draft)
        with patch("builtins.input", side_effect=["", "ABC123", "", "", ""]):
            name, vehicle = registration_form(draft)
        self.assertEqual("Sara", name)
        self.assertEqual(("ABC123", "Toyota", "Corolla", "White"),
                         (vehicle.plate_number, vehicle.make, vehicle.model, vehicle.color))

    def test_report_includes_observed_peak_demand(self):
        car, _ = self.c.member()
        self.c.gate.validate_entry(self.c.guard, car.plate_number)
        report = self.s.generate_report(self.c.admin, self.s.now() - timedelta(minutes=1), self.s.now())
        self.assertIn("observed peak committed capacity 1/2 (50.0%)", report)
        self.assertIn("observed peak demand including waitlist 1 vehicles", report)

    def test_console_registration_permit_approval_entry_and_exit(self):
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as directory:
            inputs = ["student", "Campus-demo-2026", "2", "DOC123", "Toyota", "Corolla", "White",
                      "4", "1", str(self.c.pdf), "0", "admin", "Campus-demo-2026",
                      "13", "1", "y", "Evidence reviewed", "n", "0", "guard", "Campus-demo-2026",
                      "2", "1", "DOC123", "", "3", "1", "DOC123", "0", "quit"]
            result = subprocess.run(
                [sys.executable, "-B", str(root / "main.py"), "--data-dir", directory],
                input="\n".join(inputs) + "\n", text=True, capture_output=True, timeout=30,
                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertNotIn("Could not complete", result.stdout)
            self.assertNotIn("Unexpected error", result.stdout)
            self.assertIn("GRANTED: Permit verified.", result.stdout)
            self.assertIn("GRANTED: Exit recorded.", result.stdout)
            saved, _ = ProgramStore(Path(directory) / "state.json").load()
            self.assertFalse(saved.is_inside("DOC123"))
            self.assertEqual("issued", saved.permits[0].status.value)

    def test_console_guest_self_submission_administration_review_and_return(self):
        root = Path(__file__).resolve().parents[1]
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        with TemporaryDirectory() as directory:
            inputs = ["guest-register", "visitor-demo", "Visitor", "visitor@example.com",
                      "2", "student@campus.example", "1", start.isoformat(),
                      (start + timedelta(hours=2)).isoformat(), "VIS123", "identity", "Research",
                      "Toyota", "Corolla", "White", "0", "admin", "Campus-demo-2026",
                      "14", "1", "y", "Host and identity verified", "0", "quit"]
            def run_console(values):
                result = subprocess.run(
                    [sys.executable, "-B", str(root / "main.py"), "--data-dir", directory],
                    input="\n".join(values) + "\n", text=True, capture_output=True,
                    timeout=30, encoding="utf-8",
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertNotIn("Could not complete", result.stdout)
                self.assertNotIn("Unexpected error", result.stdout)
                return result.stdout
            run_console(inputs)
            saved, _ = ProgramStore(Path(directory) / "state.json").load()
            guest = saved.guest_passes[0]
            self.assertEqual(PassStatus.APPROVED, guest.status)
            output = run_console([guest.account.university_id, "visitor-demo", "3", "0", "quit"])
            self.assertIn(guest.qr_code, output)
