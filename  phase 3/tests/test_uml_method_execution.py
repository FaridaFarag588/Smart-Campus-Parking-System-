# The expected list comes from the design specification. A temporary observer records which
# methods really run and what they return, so merely defining a method cannot satisfy this
# check.

"""Execute every named operation in the original class diagram."""

from scps.demo import create_demo_vehicle

import json
from pathlib import Path
from datetime import timedelta
import sys
import unittest

import bundled_qr_test_setup
import scps
from scps.scenarios import Scenario
from scps.violations import Payment


class EveryFunctionTests(unittest.TestCase):
    def test_all_75_original_operations_are_executed(self):
        from design_specification import SPEC as spec
        by_code = {}
        required = set()
        for class_name, row in spec["classes"].items():
            for method in row["methods"]:
                name = class_name + "." + method["name"]
                required.add(name)
                function = getattr(getattr(scps, class_name), method["name"])
                by_code.setdefault(function.__code__, set()).add(name)
        observed = set()
        returns = []

        # Observe actual UML calls and return values during the scenario.
        def trace(frame, event, arg):
            if event == "call":
                observed.update(by_code.get(frame.f_code, ()))
            elif event == "return" and frame.f_code in by_code:
                for name in by_code[frame.f_code]:
                    returns.append((name, arg))

        # Keep the existing observer so the test can restore it after measuring method calls.
        previous = sys.getprofile()
        sys.setprofile(trace)
        try:
            c = Scenario("every original function")
            self.addCleanup(c.directory.cleanup)
            s = c.system
            member = c.student
            self.assertTrue(member.login("Campus-demo-2026"))
            self.assertTrue(
                member.validate(
                    json.dumps(
                        {
                            "fullName": member.fullName,
                            "universityId": member.universityId,
                        }
                    )
                )
            )
            self.assertIs(member.getProfile(), member)
            member.updateProfile("Mariam Hassan", "student@campus.example")
            car = create_demo_vehicle("CU123", "Toyota", "Corolla", "White")
            self.assertTrue(member.register(member.fullName, member.universityId, car))
            backup = create_demo_vehicle("CU456", "Toyota", "Yaris", "Blue")
            self.assertTrue(member.registerVehicle(backup))
            member.switchActiveVehicle(backup.vehicleId)
            backup.deactivate()
            car.activate()
            self.assertTrue(car.matchesPlate("CU 123"))
            self.assertFalse(car.isEmergency())
            self.assertTrue(car.isPlateUnique("AVAILABLE1"))
            permit = member.requestPermit(car.vehicleId, c.pdf)
            # submit is a void UML operation; the pending object is already stored.
            permit.submit()
            self.assertIs(member.viewPermitStatus(), permit)
            self.assertIs(c.admin.reviewPermit(permit.permitId), permit)
            self.assertIsNone(c.admin.approvePermit(permit.permitId))
            self.assertTrue(permit.isValid())
            self.assertEqual(scps.PermitStatus.ISSUED, permit.getStatus())
            self.assertTrue(permit.getDocument().is_file())
            permit.suspend(1)
            c.clock.advance(1441)
            self.assertTrue(permit.isValid())
            second_car = create_demo_vehicle("SECOND1", "A", "B", "C")
            c.student2.register(
                c.student2.fullName, c.student2.universityId, second_car
            )
            rejected = c.student2.requestPermit(second_car.vehicleId, c.pdf)
            c.admin.rejectPermit(rejected.permitId, "Unreadable license")
            self.assertEqual(scps.PermitStatus.REJECTED, rejected.status)

            guest = c.guest()
            self.assertIs(c.admin.reviewGuestPass(guest.passId), guest)
            c.admin.approveGuestPass(guest.passId)
            token = guest.generateQR()
            self.assertEqual("Toyota", guest.getDetails().make)
            pending = c.guest("VIS2")
            c.clock.advance(2)
            s.presented_identity = "demo-identity"
            c.guard.reviewGuestPass(
                pending.passId, True, "Host contacted and identity checked"
            )
            self.assertTrue(pending.isValid(s.now()))
            pending.markUsed()
            self.assertTrue(c.guard.verifyQR(token))
            visitor_gate = s.gates[2]
            visitor_gate.presented_plate = guest.details.plate
            c.guard.manualOpen(visitor_gate.gateId, "Guest pass verified")
            s.exit(c.guard, visitor_gate.gateId, guest.details.plate)
            to_reject = c.guest("VIS3")
            c.admin.rejectGuestPass(to_reject.passId, "Sponsor withdrew invitation")

            notice = scps.Notification("notification")
            self.assertTrue(notice.send(member))
            mail = scps.EmailNotification("email")
            mail.attachQR(token)
            self.assertTrue(mail.send(member))
            self.assertEqual(token, mail.qr_code)
            push = scps.PushNotification("push")
            self.assertTrue(push.send(member))

            s.current_user = c.guard
            c.guard.assigned_gate_id = c.gate.gateId
            self.assertTrue(c.gate.validateEntry(car.plateNumber).granted)
            c.gate.openBarrier()
            s.exit(c.guard, c.gate.gateId, car.plateNumber)
            c.gate.validateEntry("MANUAL1")
            c.guard.manualOpen(c.gate.gateId, "Documents inspected")
            s.exit(c.guard, c.gate.gateId, "MANUAL1")
            c.guard.denyEntry("REFUSED1", "Host denied the visit")
            s.access_log.record("CONTRACT_CHECK", car.plateNumber, c.guard.userId)
            self.assertTrue(s.access_log.query(s.now() - timedelta(days=2), s.now()))
            self.assertIn(
                "SCPS operations report",
                c.admin.generateReport(s.now() - timedelta(days=2), s.now()),
            )

            s.observed_lot = c.lot
            self.assertTrue(c.officer.checkPermit(car.plateNumber))
            violation = c.officer.logViolation(
                car.plateNumber, scps.ViolationType.NO_PERMIT, c.photo
            )
            violation.attachPhoto(c.photo)
            self.assertIs(violation.getOwner(), member)
            fine = member.viewFines()[0]
            self.assertIsInstance(
                fine.calculateAmount(scps.ViolationType.NO_PERMIT), float
            )
            payment = Payment(fine, fine.amount, "direct-process")
            self.assertTrue(payment.process(scps.CardDetails("approve")))
            fine.payments.append(payment)
            fine.markPaid()
            self.assertIn("Receipt", payment.generateReceipt())
            c.officer.logViolation(
                car.plateNumber, scps.ViolationType.NO_PERMIT, c.photo
            )
            another = member.viewFines()[-1]
            self.assertEqual(
                scps.PaymentStatus.SUCCESS,
                member.payFine(
                    another.fineId, scps.CardDetails("approve", "public-method")
                ).status,
            )
            c.admin.setFineAmount(scps.ViolationType.NO_PERMIT, 225)

            self.assertIsInstance(c.lot.getAvailability(), int)
            spot = c.lot.spots[0]
            spot.occupy()
            self.assertTrue(spot.isOccupied)
            spot.free()
            c.lot.updateOccupancy(spot.spotId, True)
            c.lot.spots[1].occupy()
            self.assertTrue(c.lot.isFull())
            entry = member.joinWaitlist(c.lot.lotId)
            self.assertEqual(1, entry.getPosition())
            entry.remove()
            entry = member.joinWaitlist(c.lot.lotId)
            spot.free()
            c.lot.holdSpace(spot.spotId, 10)
            reservation = s.reservations[-1]
            self.assertFalse(reservation.isExpired(s.now()))
            reservation.confirm()
            reservation.cancel()
            spot.occupy()
            member.joinWaitlist(c.lot.lotId)
            spot.free()
            c.lot.holdSpace(spot.spotId, 10)
            c.lot.releaseHold(spot.spotId)

            for item in c.lot.spots:
                item.free()
            c.gate.prepare_offline_cache(c.guard)
            c.gate.is_online = False
            c.gate.validateEntry(car.plateNumber)
            c.gate.is_online = True
            c.gate.syncOfflineEvents()
            self.assertFalse(c.gate.offline_events)
            permit.cancel()
            member.logout()
            self.assertFalse(member.logged_in)
        finally:
            sys.setprofile(previous)
        self.assertEqual(
            required,
            observed,
            "Unexecuted original functions: " + ", ".join(sorted(required - observed)),
        )
        contract_types = {
            class_name + "." + method["name"]: method["returns"]
            for class_name, row in spec["classes"].items()
            for method in row["methods"]
        }
        for name, value in returns:
            expected = contract_types[name]
            with self.subTest(function=name, return_type=expected):
                if expected == "void":
                    self.assertIsNone(value)
                elif expected == "boolean":
                    self.assertIs(type(value), bool)
                elif expected == "int":
                    self.assertIs(type(value), int)
                elif expected == "double":
                    self.assertIs(type(value), float)
                elif expected == "String":
                    self.assertIsInstance(value, str)
                elif expected.startswith("List"):
                    self.assertIsInstance(value, list)
                elif expected == "File":
                    self.assertIsInstance(value, Path)
                else:
                    self.assertIsInstance(value, getattr(scps, expected))


if __name__ == "__main__":
    unittest.main()
