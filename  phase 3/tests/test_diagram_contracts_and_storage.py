# These checks compare Python classes with the original diagram specification and follow records
# through save, restart and offline replay. The checks at the end also execute the design
# demonstrations.

"""Verify the original UML contract, all runnable diagrams and saved-state recovery."""

from scps.demo import create_demo_vehicle

import inspect
import json
from pathlib import Path
import unittest
from datetime import date

import bundled_qr_test_setup
import scps
from scps.adapters import QrRenderer
from scps.scenarios import PROGRAMS, Scenario, run_program
from scps.storage import ProgramStore, InstanceLock


ROOT = Path(__file__).resolve().parents[1]
# Use the original design manifest as the expected contract.
from design_specification import SPEC


class OriginalContractTests(unittest.TestCase):
    # Walk through the original specification and check that each class and method accepts
    # the documented arguments.
    def test_every_original_class_and_function_is_present_with_its_parameters(self):
        names = {"from": "from_date"}
        for name, contract in SPEC["classes"].items():
            cls = getattr(scps, name)
            for method in contract["methods"]:
                with self.subTest(class_name=name, function=method["name"]):
                    function = getattr(cls, method["name"])
                    parameters = list(inspect.signature(function).parameters.values())[
                        1:
                    ]
                    self.assertEqual(
                        [names.get(p["name"], p["name"]) for p in method["parameters"]],
                        [p.name for p in parameters],
                    )

    # Compare the required fields and links with actual objects in the demonstration
    # campus.
    def test_every_original_attribute_and_relationship_is_present(self):
        c = Scenario("attribute and relationship audit")
        self.addCleanup(c.directory.cleanup)
        car, permit = c.member()
        guest = c.guest(approved=True)
        violation = c.citation()
        fine = c.system.fines[0]
        payment = c.student.payFine(fine.fineId, scps.CardDetails("approve"))
        for spot in c.lot.spots:
            spot.sensor_occupied = True
        entry = c.student.joinWaitlist(c.lot.lotId)
        c.lot.updateOccupancy(c.lot.spots[0].spotId, False)
        reservation = c.system.reservations[0]
        objects = {
            "User": c.student,
            "UniversityMember": c.student,
            "SecurityGuard": c.guard,
            "EnforcementOfficer": c.officer,
            "AdministrationSystem": c.admin,
            "Vehicle": car,
            "Permit": permit,
            "GuestPass": guest,
            "Violation": violation,
            "Fine": fine,
            "Payment": payment,
            "ParkingLot": c.lot,
            "ParkingSpot": c.lot.spots[0],
            "WaitlistEntry": entry,
            "Reservation": reservation,
            "Gate": c.gate,
            "AccessLog": c.system.access_log.entries[-1],
            "Notification": scps.Notification("notice"),
            "EmailNotification": scps.EmailNotification("email"),
            "PushNotification": scps.PushNotification("push"),
        }
        for name, contract in SPEC["classes"].items():
            for field in contract["attributes"]:
                with self.subTest(class_name=name, field=field):
                    self.assertTrue(hasattr(objects[name], field))
        self.assertIs(car.owner, c.student)
        self.assertIs(permit.vehicle, car)
        self.assertIn(c.lot, permit.validIn)
        self.assertIs(guest.host, c.student)
        self.assertIs(fine.violation, violation)
        self.assertIs(payment.fine, fine)
        self.assertIs(reservation.spot.lot, c.lot)

    # Call methods with documented return types and inspect their results.
    def test_boolean_and_void_method_return_contracts(self):
        c = Scenario("return types")
        self.addCleanup(c.directory.cleanup)
        car = create_demo_vehicle("CU123", "A", "B", "C")
        self.assertIs(
            c.student.register(c.student.fullName, c.student.universityId, car), True
        )
        backup = create_demo_vehicle("CU456", "A", "B", "C")
        self.assertIs(c.student.registerVehicle(backup), True)
        self.assertIsNone(c.student.switchActiveVehicle(car.vehicleId))
        permit = c.student.requestPermit(car.vehicleId, c.pdf)
        self.assertIsNone(c.admin.approvePermit(permit.permitId))
        self.assertIs(permit.isValid(), True)
        self.assertIsNone(permit.suspend(1))
        self.assertIsNone(permit.cancel())
        self.assertIs(c.student.getProfile(), c.student)
        self.assertIsInstance(c.admin.generateReport(date.today(), date.today()), str)

    # Ask for a specific space and verify the hold applies to that exact space.
    def test_public_hold_space_function_uses_the_given_space(self):
        c = Scenario("holdSpace")
        self.addCleanup(c.directory.cleanup)
        c.member()
        for spot in c.lot.spots:
            spot.occupy()
        c.student.joinWaitlist(c.lot.lotId)
        spot = c.lot.spots[1]
        # Physical space becomes free before the sequence invokes holdSpace.
        spot.free()
        self.assertIsNone(c.lot.holdSpace(spot.spotId, 10))
        self.assertIs(c.system.reservations[-1].spot, spot)
        self.assertIsNone(c.lot.releaseHold(spot.spotId))

    # Resolve a named violation against the current campus rates so the fine uses the
    # locally published amount.
    def test_standard_violation_values_resolve_to_local_published_rates(self):
        c = Scenario("published type constants")
        self.addCleanup(c.directory.cleanup)
        c.member()
        c.admin.setFineAmount(scps.ViolationType.UNAUTHORIZED_ZONE, 275)
        c.officer.logViolation("CU123", scps.ViolationType.UNAUTHORIZED_ZONE, c.photo)
        self.assertEqual(c.system.fines[0].amount, 275)

    # Present a bad QR after a valid one. A previous successful scan must not authorize
    # the new request.
    def test_invalid_qr_clears_previous_verified_context(self):
        c = Scenario("QR context")
        self.addCleanup(c.directory.cleanup)
        guest = c.guest(approved=True)
        c.clock.advance(2)
        self.assertTrue(c.guard.verifyQR(guest.qrCode))
        self.assertFalse(c.guard.verifyQR("invalid"))
        self.assertIsNone(c.system.verified_guest)

    # Try an insufficient payment and repeat a successful attempt. Inspect the balance and
    # the earlier successful result.
    def test_payment_process_prevents_underpayment_and_preserves_success_on_retry(self):
        from scps.violations import Payment

        c = Scenario("payment verification")
        self.addCleanup(c.directory.cleanup)
        c.member()
        c.citation()
        fine = c.system.fines[0]
        underpaid = Payment(fine, 1, "underpayment")
        with self.assertRaises(scps.ParkingError):
            underpaid.process(scps.CardDetails("approve"))
        self.assertEqual(scps.FineStatus.UNPAID, fine.status)
        payment = Payment(fine, fine.amount, "verified")
        self.assertTrue(payment.process(scps.CardDetails("approve")))
        original_id = payment.transactionId
        fine.payments.append(payment)
        fine.markPaid()
        self.assertTrue(payment.process(scps.CardDetails("error")))
        self.assertEqual(original_id, payment.transactionId)
        self.assertEqual(scps.PaymentStatus.SUCCESS, payment.status)


class PersistenceTests(unittest.TestCase):
    def context(self):
        c = Scenario("saved state")
        self.addCleanup(c.directory.cleanup)
        return c

    # Save and reopen the campus. Links between records should survive, while users must
    # sign in again.
    def test_reload_preserves_graph_and_logs_out_sessions(self):
        c = self.context()
        car, permit = c.member()
        guest = c.guest(approved=True)
        c.citation()
        fine = c.system.fines[0]
        c.student.payFine(fine.fineId, scps.CardDetails("approve", "receipt-one"))
        store = ProgramStore(c.root / "state.json")
        store.save(c.system, c.clock)
        restored, clock = store.load()
        student = restored.authenticate("student", "Campus-demo-2026")
        self.assertIs(student.vehicles[0].owner, student)
        self.assertIs(student.permits[0], restored.permits[0])
        self.assertIn(restored.lots[0], restored.permits[0].valid_in)
        self.assertIs(restored.fines[0].payments[0].fine, restored.fines[0])
        self.assertIs(restored.guest_passes[0].host, student)
        self.assertIs(restored.current_user, student)
        self.assertFalse(
            next(u for u in restored.users if u.university_id == "admin").logged_in
        )
        self.assertEqual(guest.qrCode, restored.guest_passes[0].qrCode)
        self.assertTrue(
            any(
                Path(path).is_file()
                for message in restored.outbox
                for path in message.attachments
            )
        )

    # Restart with offline events waiting, then synchronize twice. Each recorded event
    # should be applied once.
    def test_offline_queue_survives_restart_and_replays_once(self):
        c = self.context()
        car, _ = c.member()
        c.gate.prepare_offline_cache(c.guard)
        c.gate.is_online = False
        self.assertTrue(c.gate.validate_entry(c.guard, car.plateNumber).granted)
        self.assertFalse(c.system.is_inside(car.plateNumber))
        store = ProgramStore(c.root / "state.json")
        store.save(c.system, c.clock)
        restored, clock = store.load()
        guard = restored.authenticate("guard", "Campus-demo-2026")
        gate = restored.gates[0]
        gate.is_online = True
        self.assertEqual(1, gate.sync_offline_events(guard))
        self.assertTrue(restored.is_inside(car.plateNumber))
        self.assertEqual(0, gate.sync_offline_events(guard))

    # Change a queued event after it was recorded. Verification should preserve the queue
    # for review.
    def test_tampered_offline_events_preserve_queue_for_review(self):
        c = self.context()
        car, _ = c.member()
        c.gate.prepare_offline_cache(c.guard)
        c.gate.is_online = False
        c.gate.validate_entry(c.guard, car.plateNumber)
        c.gate.offline_events[0]["plate"] = "TAMPERED"
        c.gate.is_online = True
        with self.assertRaises(scps.ParkingError):
            c.gate.sync_offline_events(c.guard)
        self.assertEqual(1, len(c.gate.offline_events))
        self.assertFalse(c.system.offline_synced)

    # Change central capacity before replay. The recorded offline event must not force an
    # extra vehicle into a full lot.
    def test_replay_conflict_does_not_overbook_central_parking(self):
        c = self.context()
        car, _ = c.member()
        c.gate.prepare_offline_cache(c.guard)
        c.gate.is_online = False
        c.gate.validate_entry(c.guard, car.plateNumber)
        for spot in c.lot.spots:
            spot.sensor_occupied = True
        c.gate.is_online = True
        c.gate.sync_offline_events(c.guard)
        self.assertEqual(0, c.lot.availableSpaces)
        self.assertEqual(1, len(c.gate.sync_conflicts))
        self.assertFalse(c.system.is_inside(car.plateNumber))

    # Open an invalid snapshot and verify that reporting the error leaves the original
    # file intact.
    def test_invalid_snapshot_is_reported_without_overwriting_it(self):
        c = self.context()
        path = c.root / "state.json"
        path.write_text("{ broken json", encoding="utf-8")
        with self.assertRaises(scps.ParkingError):
            ProgramStore(path).load()
        self.assertEqual("{ broken json", path.read_text())

    # Try opening the same data folder twice. Only one writer should be able to change it
    # at a time.
    def test_instance_lock_prevents_two_writers(self):
        c = self.context()
        with InstanceLock(c.root / "program.lock"):
            with self.assertRaises(scps.ParkingError):
                with InstanceLock(c.root / "program.lock"):
                    pass


class DiagramProgramsTests(unittest.TestCase):
    # Run every diagram in turn and save the trace of the outcomes observed.
    def test_all_original_diagram_programs_execute_successfully(self):
        results = []
        for name in SPEC["diagram_programs"]:
            with self.subTest(program=name):
                result = run_program(name)
                self.assertGreater(result["passed"], 0)
                results.append(result)
        (ROOT / "reports").mkdir(exist_ok=True)
        (ROOT / "reports" / "diagram-execution.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.assertEqual(15, len(results))


if __name__ == "__main__":
    unittest.main()
