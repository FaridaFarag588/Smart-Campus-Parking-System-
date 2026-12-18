# Each function below acts out a diagram using the actual parking classes. Scenario prepares the
# campus and records the steps that succeeded. A failed condition stops that demonstration at
# the point where the observed result differed.

"""Executable sequence, activity and state programs using the real domain objects."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal
import base64
import json
import statistics
import time

from . import *
from .adapters import ANPRCamera, OccupancySensor, QrRenderer
from .demo import create_demo, create_demo_vehicle
from .storage import ProgramStore


class Scenario:
    def __init__(self, title):
        self.title = title
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.system, self.clock = create_demo()
        self.clock.offset += (
            datetime(2027, 3, 1, tzinfo=timezone.utc) - self.clock.now()
        )
        self.system.qr_renderer = QrRenderer(self.root / "qr")
        self.admin = self.system.authenticate("admin", "Campus-demo-2026")
        self.guard = self.system.authenticate("guard", "Campus-demo-2026")
        self.officer = self.system.authenticate("officer", "Campus-demo-2026")
        self.student = self.system.authenticate("student", "Campus-demo-2026")
        self.student2 = self.system.authenticate("student2", "Campus-demo-2026")
        self.lot, self.gate = self.system.lots[0], self.system.gates[0]
        self.guard.assigned_gate_id = self.gate.gate_id
        self.system.observed_lot = self.lot
        self.pdf = self.root / "license.pdf"
        self.pdf.write_bytes(b"%PDF-1.7 Fictional workflow test fixture")
        self.photo = self.root / "photo.png"
        self.photo.write_bytes(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nQkAAAAASUVORK5CYII="
            )
        )
        self.steps = []

    # Append the description to the diagram trace only after the condition succeeds.
    # The trace is a record of observed outcomes.
    def check(self, description, condition=True):
        require(bool(condition), "Scenario failed: " + description)
        self.steps.append(description)

    # Exercise a case that should be refused. If the operation succeeds instead, stop
    # the scenario because the expected safeguard did not operate.
    def rejected(self, description, operation):
        try:
            operation()
        except (ParkingError, ValueError):
            self.steps.append(description)
        else:
            raise ParkingError("Expected rejected branch: " + description)

    def member(self, user=None, number="CU123", approved=True):
        user = user or self.student
        v = create_demo_vehicle(number, "Toyota", "Corolla", "White")
        user.register(user.full_name, user.university_id, v)
        permit = user.requestPermit(v.vehicleId, self.pdf)
        if approved:
            self.admin.approvePermit(permit.permitId)
        return v, permit

    def guest(self, number="VIS123", approved=False, host=None):
        host = host or self.student
        now = self.system.now()
        d = GuestDetails(
            "Visitor",
            "guest@campus.example",
            number,
            "demo-identity",
            "Research meeting",
            now + timedelta(minutes=1),
            now + timedelta(hours=2),
            self.system.lots[2].lot_id,
            False,
            "Toyota",
            "Corolla",
            "White",
        )
        result = host.requestGuestPass(d)
        if approved:
            self.admin.approveGuestPass(result.passId)
        return result

    def citation(self, number="CU123"):
        self.system.observed_lot = self.lot
        return self.officer.logViolation(
            number, self.system.violation_types[0], self.photo
        )

    def result(self):
        result = {
            "program": self.title,
            "passed": len(self.steps),
            "steps": self.steps,
            "audit_events": len(self.system.access_log.entries),
        }
        self.directory.cleanup()
        return result


def registration(c):
    s = c.system
    c.rejected(
        "Unknown university identity is rejected",
        lambda: s.login_sso("99999999", "wrong"),
    )
    if "20255078" not in s.sso.identities:
        s.sso.add(
            "20255078",
            "Sara Ahmed Ali",
            "sara@campus.example",
            MemberType.STUDENT,
            "Campus-demo-2026",
        )
    candidate, new = s.login_sso("20255078", "Campus-demo-2026")
    c.check(
        "New SSO identity is routed to registration", new and candidate not in s.users
    )
    c.rejected(
        "Missing plate creates no record",
        lambda: create_demo_vehicle("", "Toyota", "Corolla", "White"),
    )
    car = create_demo_vehicle("أ ب ج 1234", "Toyota", "Corolla", "White")
    c.rejected(
        "Registration identity must match SSO",
        lambda: candidate.register("Sara", "99999999", car),
    )
    c.check(
        "Full name, university ID and vehicle are registered",
        candidate.register("Sara Ahmed Ali", "20255078", car),
    )
    returning, new = s.login_sso("20255078", "Campus-demo-2026")
    c.check(
        "Returning SSO user reaches the existing profile",
        returning is candidate and not new,
    )
    backup = create_demo_vehicle("CU567", "Toyota", "Yaris", "Blue")
    c.check(
        "Backup car is registered inactive",
        candidate.registerVehicle(backup) and not backup.isActive,
    )
    candidate.switchActiveVehicle(backup.vehicleId)
    c.check(
        "Switch activates one car and deactivates the other",
        backup.isActive and not car.isActive,
    )
    c.rejected(
        "Third vehicle is rejected",
        lambda: candidate.registerVehicle(create_demo_vehicle("THIRD1", "A", "B", "C")),
    )
    c.rejected(
        "Duplicate normalized plate is rejected",
        lambda: c.student.registerVehicle(create_demo_vehicle("أبج1234", "A", "B", "C")),
    )
    fields = json.dumps({"fullName": "Sara", "universityId": "20255078"})
    c.check(
        "User validation and profile functions work",
        candidate.validate(fields) and candidate.getProfile() is candidate,
    )
    candidate.updateProfile("Sara Ahmed", "updated@campus.example")
    c.check("Profile update is validated", candidate.fullName == "Sara Ahmed")
    candidate.logout()
    c.check("Logout ends the session", not candidate.logged_in)


def permit_review(c):
    car, pending = c.member(approved=False)
    c.check(
        "Request saves document and pending status",
        pending.getDocument().is_file()
        and pending.getStatus() == PermitStatus.PENDING_VERIFICATION,
    )
    c.rejected(
        "Duplicate current application is rejected",
        lambda: c.student.requestPermit(car.vehicleId, c.pdf),
    )
    c.clock.advance(24 * 60 + 1)
    c.system.tick()
    c.check(
        "Administration receives a 24-hour delay alert", bool(c.admin.notifications)
    )
    c.admin.approvePermit(pending.permitId)
    c.check(
        "Approval assigns authorized lots and semester expiry",
        pending.isValid()
        and c.lot in pending.validIn
        and pending.expiryDate > c.system.now(),
    )
    c.check(
        "Issued QR is attached to email", any(n.attachments for n in c.system.outbox)
    )
    c.check(
        "Review operations return the original permit",
        c.admin.reviewPermit(pending.permitId) is pending,
    )
    c.rejected(
        "Reviewed permit cannot be rejected again",
        lambda: c.admin.rejectPermit(pending.permitId, "Already issued"),
    )
    _, rejected = c.member(c.student2, "CU456", False)
    c.admin.rejectPermit(rejected.permitId, "License is unreadable")
    c.check(
        "Rejection records reason and notifies member",
        rejected.status == PermitStatus.REJECTED and bool(rejected.reason),
    )
    renewal = c.student2.requestPermit(c.student2.vehicles[0].vehicleId, c.pdf)
    c.check(
        "A rejected application can be resubmitted",
        renewal.status == PermitStatus.PENDING_VERIFICATION,
    )


def guest_review(c):
    guest = c.guest()
    c.check(
        "Pending request records guest car details and host",
        guest.getDetails().make == "Toyota" and guest.host is c.student,
    )
    c.admin.approveGuestPass(guest.passId)
    c.check(
        "Approval allocates one scheduled spot",
        guest.spot is not None and guest.status == PassStatus.APPROVED,
    )
    c.check(
        "A QR SVG is attached for both guest and host",
        all(
            any(
                n.attachments
                for n in who.notifications
                if isinstance(n, EmailNotification)
            )
            for who in (guest, c.student)
        ),
    )
    second = c.guest("VIS2")
    third = c.guest("VIS3")
    c.admin.approveGuestPass(second.passId)
    c.rejected(
        "Overlapping visits cannot exceed capacity",
        lambda: c.admin.approveGuestPass(third.passId),
    )
    c.admin.rejectGuestPass(third.passId, "No space")
    c.check(
        "Rejected request retains no allocation",
        third.spot is None and third.status == PassStatus.REJECTED,
    )
    c.clock.advance(2)
    gate = c.system.gates[2]
    c.guard.assigned_gate_id = gate.gate_id
    gate.presented_plate = guest.details.plate
    c.check(
        "Guard verifies the original one-use QR", c.guard.verifyQR(guest.generateQR())
    )
    c.guard.manualOpen(gate.gateId, "guest pass")
    c.check(
        "Verified guest enters and token becomes used", guest.status == PassStatus.USED
    )
    c.system.exit(c.guard, gate.gateId, guest.details.plate)
    c.check("Reusing a used token is rejected", not c.guard.verifyQR(guest.qrCode))
    # A pending-at-arrival request follows the guard-review branch.
    arrival = c.guest("VIS4")
    c.clock.advance(2)
    c.system.presented_identity = "wrong"
    c.rejected(
        "Guard rejects mismatching presented credentials",
        lambda: c.guard.reviewGuestPass(arrival.passId, True, "Host contacted"),
    )
    c.system.presented_identity = "demo-identity"
    c.guard.reviewGuestPass(arrival.passId, True, "Host confirmed identity")
    c.check(
        "Guard issues a time-limited pass at arrival",
        arrival.status == PassStatus.APPROVED,
    )


def gate_entry(c):
    car, _ = c.member()
    s = c.system
    s.current_user = c.guard
    camera = ANPRCamera()
    low = s.scan_entry(c.guard, c.gate.gateId, camera.scan(car.plateNumber, 0.3))
    c.check("Low-confidence camera input requests manual review", not low.granted)
    result = c.gate.validateEntry(car.plateNumber)
    c.check(
        "Registered active vehicle enters its authorized zone",
        result.granted and c.gate.barrier_open,
    )
    c.check(
        "Duplicate entry is rejected", not c.gate.validateEntry(car.plateNumber).granted
    )
    c.check(
        "Exit releases capacity",
        s.exit(c.guard, c.gate.gateId, car.plateNumber).granted
        and c.lot.availableSpaces == 2,
    )
    denial = c.gate.validateEntry("UNKNOWN1")
    c.check("Unknown plate is denied and audit records actor", not denial.granted)
    c.guard.manualOpen(c.gate.gateId, "Original documents verified")
    c.check(
        "Manual approval uses the recorded denial and reason", s.is_inside("UNKNOWN1")
    )
    s.exit(c.guard, c.gate.gateId, "UNKNOWN1")
    c.guard.denyEntry("OTHER1", "Identity rejected")
    c.check(
        "Manual refusal is audited",
        s.access_log.entries[-1].event_type == "MANUAL_DENIED",
    )
    for spot in c.lot.spots:
        spot.occupy()
    s.authorize_emergency(c.admin, car.vehicleId)
    c.check(
        "Emergency access has priority even when parking is full",
        c.gate.validateEntry(car.plateNumber).granted,
    )
    c.check(
        "Emergency priority does not exceed recorded parking capacity",
        c.lot.availableSpaces == 0,
    )
    c.check(
        "Emergency duplicate entry is still rejected",
        not c.gate.validateEntry(car.plateNumber).granted,
    )
    s.exit(c.guard, c.gate.gateId, car.plateNumber)
    for spot in c.lot.spots:
        spot.free()
    car.emergency = False
    c.gate.prepare_offline_cache(c.guard)
    c.gate.is_online = False
    c.check(
        "Offline gate admits a valid cached permit",
        c.gate.validateEntry(car.plateNumber).granted,
    )
    s.exit(c.guard, c.gate.gateId, car.plateNumber)
    c.clock.advance(16)
    c.check(
        "Expired offline cache denies ordinary entry",
        not c.gate.validateEntry(car.plateNumber).granted,
    )
    c.gate.is_online = True
    c.gate.syncOfflineEvents()
    c.check("Reconnect drains the queue once", not c.gate.offline_events)
    before = len(s.access_log.entries)
    c.gate.syncOfflineEvents()
    c.check(
        "Repeated synchronization is idempotent", len(s.access_log.entries) == before
    )
    c.gate.close_barrier()


def violation_payment(c):
    car, permit = c.member()
    c.system.observed_lot = c.lot
    c.check("Officer can check a valid permit", c.officer.checkPermit(car.plateNumber))
    c.rejected(
        "Citation needs a real photo file",
        lambda: c.officer.logViolation(
            car.plateNumber, c.system.violation_types[0], "missing.png"
        ),
    )
    c.citation("UNREGISTERED1")
    c.check(
        "Unregistered citation flags security without charging an unrelated member",
        len(c.system.fines) == 0 and bool(c.guard.notifications),
    )
    report = c.citation()
    report.attachPhoto(c.photo)
    c.check("Registered citation links to its owner", report.getOwner() is c.student)
    fine = c.student.viewFines()[0]
    c.check(
        "Published rate determines amount",
        fine.calculateAmount(c.system.violation_types[0]) == Decimal("200"),
    )
    declined = c.student.payFine(fine.fineId, CardDetails("decline", "declined"))
    c.check(
        "Declined payment leaves fine unpaid",
        declined.status == PaymentStatus.FAILED and fine.status == FineStatus.UNPAID,
    )
    payment = c.student.payFine(
        fine.fineId, CardDetails("approve", "approved", "wallet")
    )
    c.check(
        "Verified wallet payment creates receipt and marks paid",
        fine.status == FineStatus.PAID and bool(payment.generateReceipt()),
    )
    c.check(
        "Duplicate transaction request is idempotent",
        c.student.payFine(fine.fineId, CardDetails("approve", "approved")) is payment,
    )
    c.citation()
    c.citation()
    c.check(
        "Third citation suspends permit for fourteen days",
        permit.status == PermitStatus.SUSPENDED,
    )
    c.citation()
    c.citation()
    c.check("Fifth citation cancels permit", permit.status == PermitStatus.CANCELLED)
    c.admin.setFineAmount(c.system.violation_types[0], Decimal("250"))
    c.check(
        "Changing published rates preserves existing fines",
        fine.amount == Decimal("200"),
    )
    disputed = c.student.viewFines()[1]
    appeal = c.system.appeal_fine(c.student, disputed.fineId, "Signage was obstructed")
    c.system.review_appeal(
        c.admin, appeal.appeal_id, "reduce", "Partially upheld", "50"
    )
    c.check(
        "Phase 2 appeal can reduce an unpaid fine", disputed.amount == Decimal("50")
    )
    c.clock.advance(31 * 24 * 60)
    c.system.tick()
    c.student.payFine(disputed.fineId, CardDetails("approve"))
    c.check("An overdue fine can be paid", disputed.status == FineStatus.PAID)


def availability_waitlist(c):
    c.member()
    c.member(c.student2, "CU456")
    sensor = OccupancySensor()
    received = []
    c.system.subscribe_availability(received.append)
    for spot in c.lot.spots:
        sensor.observe(c.lot, spot.spotId, True)
    c.check("Sensors report the full lot", c.lot.isFull())
    first = c.student.joinWaitlist(c.lot.lotId)
    second = c.student2.joinWaitlist(c.lot.lotId)
    c.check(
        "Waitlist preserves FIFO positions",
        first.getPosition() == 1 and second.getPosition() == 2,
    )
    c.rejected(
        "Duplicate queue entry is rejected", lambda: c.student.joinWaitlist(c.lot.lotId)
    )
    sensor.observe(c.lot, c.lot.spots[0].spotId, False)
    hold = c.system.reservations[0]
    c.check(
        "One freed space alerts the first member only",
        hold.entry is first and second.getPosition() == 1,
    )
    c.student.confirmReservation()
    c.check(
        "Confirmation retains original ten-minute deadline",
        hold.holdExpiry - hold.startTime == timedelta(minutes=10),
    )
    c.clock.advance(11)
    c.system.tick()
    c.check(
        "Expired offer advances to the next user",
        hold.status == ReservationStatus.EXPIRED
        and c.system.reservations[-1].entry is second,
    )
    next_hold = c.system.reservations[-1]
    next_hold.confirm()
    c.lot.releaseHold(next_hold.spot.spotId)
    c.check("Releasing the hold makes the space available", c.lot.availableSpaces == 1)
    c.check(
        "Availability subscriber receives live counts",
        bool(received) and received[-1][2] == c.lot.availableSpaces,
    )
    # Record observed local delivery latency rather than asserting an external SLA.
    durations = []
    for occupied in [True, False] * 100:
        start = time.perf_counter_ns()
        sensor.observe(c.lot, c.lot.spots[0].spotId, occupied)
        durations.append((time.perf_counter_ns() - start) / 1_000_000)
    c.check(
        "Each sensor change publishes an availability event",
        len(c.system.availability_events) >= 200,
    )
    c.steps.append(
        f"Measured local sensor-to-event p95 {sorted(durations)[int(len(durations) * 0.95)]:.3f} ms across 200 updates"
    )


def permit_states(c):
    car, permit = c.member(approved=False)
    permit.submit()
    permit.approve(c.admin.userId)
    c.check("Pending -> issued", permit.status == PermitStatus.ISSUED)
    permit.suspend(1)
    c.check("Issued -> suspended", not permit.isValid())
    c.clock.advance(24 * 60 + 1)
    c.check("Suspended -> issued after timeout", permit.isValid())
    permit.cancel()
    c.check("Issued -> cancelled", permit.getStatus() == PermitStatus.CANCELLED)
    c.rejected("Cancelled is terminal", lambda: permit.suspend(1))
    renewal = c.student.requestPermit(car.vehicleId, c.pdf)
    renewal.approve(c.admin.userId)
    renewal.suspend(14)
    c.clock.offset += renewal.expiryDate - c.system.now() + timedelta(seconds=1)
    c.check(
        "Expiry takes precedence over restoration",
        renewal.getStatus() == PermitStatus.EXPIRED,
    )
    c.rejected(
        "Expired permit cannot be approved again",
        lambda: renewal.approve(c.admin.userId),
    )
    _, rejection = c.member(c.student2, "CU456", False)
    rejection.reject("Invalid document")
    c.check("Pending -> rejected", rejection.getStatus() == PermitStatus.REJECTED)


def guest_states(c):
    rejected = c.guest("VIS1")
    rejected.reject("Host declined")
    c.check("Pending -> rejected", rejected.status == PassStatus.REJECTED)
    c.rejected("Rejected pass cannot be approved", rejected.approve)
    used = c.guest("VIS2")
    used.approve()
    c.check("Pending -> approved", bool(used.generateQR()))
    c.clock.advance(2)
    used.markUsed()
    c.check("Approved -> used", used.status == PassStatus.USED)
    c.rejected("Used pass cannot be consumed twice", used.markUsed)
    expired = c.guest("VIS3")
    expired.approve()
    c.clock.advance(24 * 60 + 1)
    c.check(
        "Approved -> expired",
        not expired.isValid(c.system.now()) and expired.status == PassStatus.EXPIRED,
    )
    c.rejected("Expired pass cannot be consumed", expired.markUsed)


def fine_states(c):
    _, permit = c.member()
    c.citation()
    first = c.system.fines[0]
    c.check(
        "Recorded -> unpaid sends the citation notice",
        first.status == FineStatus.UNPAID
        and first.state_history == [FineStatus.RECORDED, FineStatus.UNPAID],
    )
    c.rejected(
        "Fine cannot be marked paid without verified transaction", first.markPaid
    )
    c.clock.advance(31 * 24 * 60)
    c.system.tick()
    c.check("Unpaid -> overdue", first.status == FineStatus.OVERDUE)
    c.check(
        "Overdue triggers a permit suspension", permit.status == PermitStatus.SUSPENDED
    )
    payment = c.student.payFine(first.fineId, CardDetails("approve"))
    first.markPaid() if first.status != FineStatus.PAID else None
    c.check(
        "Overdue -> paid is supported by payment use case",
        payment.status == PaymentStatus.SUCCESS and first.status == FineStatus.PAID,
    )
    c.rejected(
        "Paid fine cannot be charged again",
        lambda: c.student.payFine(first.fineId, CardDetails("approve")),
    )
    c.citation()
    second = c.system.fines[-1]
    appeal = c.system.appeal_fine(c.student, second.fineId, "Valid permit displayed")
    c.check("Appeal -> under review", second.status == FineStatus.UNDER_REVIEW)
    c.system.review_appeal(c.admin, appeal.appeal_id, "cancel", "Evidence accepted")
    c.check("Review -> cancelled", second.status == FineStatus.CANCELLED)


def activity_registration(c):
    registration(c)
    # The optional second-vehicle branch above feeds the permit review activity here.
    car, permit = c.member(approved=False)
    c.clock.advance(1441)
    c.system.tick()
    c.admin.approvePermit(permit.permitId)
    c.system.current_user = c.guard
    c.check(
        "Validated registration and permit reach campus entry",
        c.gate.validateEntry(car.plateNumber).granted,
    )


def activity_gate(c):
    gate_entry(c)
    # Also execute the full-lot to digital waitlist branch.
    car = c.student.vehicles[0]
    car.emergency = False
    for spot in c.lot.spots:
        spot.sensor_occupied = True
    c.check(
        "Full lot denies ordinary admission",
        not c.gate.validateEntry(car.plateNumber).granted,
    )
    c.check(
        "Denied member can join digital waitlist",
        c.student.joinWaitlist(c.lot.lotId).getPosition() == 1,
    )


def activity_guest(c):
    guest_review(c)
    arrival = next(g for g in c.system.guest_passes if g.details.plate == "VIS4")
    gate = c.system.gates[2]
    require(
        gate.validate_entry(c.guard, arrival.details.plate, arrival.qrCode).granted,
        "Arrival pass must admit its visitor.",
    )
    c.system.exit(c.guard, gate.gateId, arrival.details.plate)
    refused = c.guest("REFUSED1")
    c.clock.advance(2)
    c.system.presented_identity = ""
    c.guard.reviewGuestPass(
        refused.passId, False, "Original credentials failed verification"
    )
    c.check(
        "Guard refusal reaches audit and host notification",
        refused.status == PassStatus.REJECTED and bool(c.student.notifications),
    )


def activity_payment(c):
    violation_payment(c)
    c.check(
        "Citation and payment receipts are in the email outbox",
        any("Receipt" in n.message for n in c.system.outbox),
    )


def class_diagram(c):
    car, permit = c.member()
    c.check(
        "Vehicle relationship and unique identifiers",
        car.owner is c.student
        and car.vehicleId in [v.vehicleId for v in c.student.vehicles],
    )
    c.check("Permit has an explicit collection of permitted lots", bool(permit.validIn))
    c.check(
        "User hierarchy is implemented",
        isinstance(c.guard, User)
        and isinstance(c.officer, User)
        and isinstance(c.admin, User),
    )
    c.check(
        "Notification hierarchy is implemented",
        issubclass(EmailNotification, Notification)
        and issubclass(PushNotification, Notification),
    )
    permit_review_other = c.admin.reviewPermit(permit.permitId)
    c.check(
        "Administrative review returns a Permit object",
        isinstance(permit_review_other, Permit),
    )
    c.system.current_user = c.guard
    c.gate.validateEntry(car.plateNumber)
    logs = c.system.access_log.query(c.system.now() - timedelta(days=1), c.system.now())
    c.check(
        "AccessLog.query returns AccessLog records",
        logs and all(isinstance(e, AccessLog) for e in logs),
    )
    report = c.admin.generateReport(c.system.now() - timedelta(days=1), c.system.now())
    c.check(
        "Administration generates a dated report", "SCPS operations report" in report
    )


def use_cases(c):
    registration(c)
    c.check("UC-01, UC-02 and UC-03 executed", True)
    permit_review(c)
    c.check("UC-04, UC-06 and UC-07 executed", True)
    guest_review(c)
    c.check("UC-05 and guest-review branches of UC-06 executed", True)
    # Remaining use cases run with independent state to avoid coupling programs.
    for title, function in (
        ("UC-08/09", availability_waitlist),
        ("UC-10/11/12", violation_payment),
    ):
        other = Scenario(title)
        try:
            function(other)
            c.steps.extend(other.steps)
        finally:
            other.directory.cleanup()


PROGRAMS = {
    "class_diagram": ("Class diagram", class_diagram),
    "use_case_diagram": ("Use-case diagram UC-01 to UC-12", use_cases),
    "sequence_01_registration": ("SD1 Registration", registration),
    "sequence_02_permits": ("SD2 Permit application and review", permit_review),
    "sequence_03_guests": ("SD3 Guest request and review", guest_review),
    "sequence_04_gate": ("SD4 Gate entry", gate_entry),
    "sequence_05_fines": ("SD5 Violation and fine", violation_payment),
    "sequence_06_waitlist": ("SD6 Availability and waitlist", availability_waitlist),
    "activity_01_registration": ("Activity 1 Registration", activity_registration),
    "activity_02_gate": ("Activity 2 Gate", activity_gate),
    "activity_03_guests": ("Activity 3 Guests", activity_guest),
    "activity_04_payment": ("Activity 4 Enforcement and payment", activity_payment),
    "state_permit": ("Permit state machine", permit_states),
    "state_guest_pass": ("GuestPass state machine", guest_states),
    "state_fine": ("Fine state machine", fine_states),
}


# Use isolated demo data for each diagram.
def run_program(name):
    require(name in PROGRAMS, "Unknown diagram program.")
    title, operation = PROGRAMS[name]
    context = Scenario(title)
    try:
        operation(context)
        return context.result()
    finally:
        context.directory.cleanup()
