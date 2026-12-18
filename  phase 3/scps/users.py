# Start with User for sign-in and profile details, then follow the class for the person's role.
# Members, guards, officers and administrators call the shared parking system when a decision
# involves more than one record.

"""User classes and the actions exposed by each diagram role."""

from dataclasses import dataclass, field
import hashlib
import hmac
import secrets
from uuid import uuid4
from .values import MemberType, email, text, require


@dataclass(eq=False)
class User:
    university_id: str
    full_name: str
    email: str
    user_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    password_hash: str = field(default="", init=False, repr=False)
    notifications: list = field(default_factory=list, init=False, repr=False)
    system: object = field(default=None, init=False, repr=False)
    logged_in: bool = field(default=False, init=False)

    def __post_init__(self):
        self.university_id = text(self.university_id, "University ID")
        self.full_name = text(self.full_name, "Full name")
        self.email = email(self.email)

    # Prepare the password for later verification. The stored account record does not
    # need the original password text.
    def set_password(self, password):
        password = text(password, "Password")
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), 120000
        ).hex()
        self.password_hash = salt + ":" + digest

    def login(self, credentials):
        if not isinstance(credentials, str) or not self.password_hash:
            return False
        salt, digest = self.password_hash.split(":")
        check = hashlib.pbkdf2_hmac(
            "sha256", credentials.encode(), salt.encode(), 120000
        ).hex()
        self.logged_in = hmac.compare_digest(check, digest)
        return self.logged_in

    def logout(self):
        self.logged_in = False
        if self.system and self.system.current_user is self:
            self.system.current_user = None

    def get_profile(self):
        return {
            "id": self.user_id,
            "university_id": self.university_id,
            "name": self.full_name,
            "email": self.email,
            "role": type(self).__name__,
        }

    def update_profile(self, name, address):
        name, address = text(name, "Full name"), email(address)
        self.full_name, self.email = name, address

    def validate(self, fields):
        import json

        try:
            data = json.loads(fields) if isinstance(fields, str) else fields
            text(data["fullName"], "Full name")
            email(data.get("email", self.email))
            return data["universityId"] == self.university_id
        except (KeyError, TypeError, ValueError):
            return False

    def getProfile(self):
        """Class diagram returns the user profile object."""
        return self

    def updateProfile(self, name, email):
        self.update_profile(name, email)

    @property
    def userId(self):
        return self.user_id

    @property
    def universityId(self):
        return self.university_id

    @property
    def fullName(self):
        return self.full_name

    @property
    def passwordHash(self):
        return self.password_hash


# Member commands delegate shared policy checks to the parking system.
@dataclass(eq=False)
class GuestUser(User):
    """Temporary visitor account from the elicitation visitor-entry workflow."""

    expires_at: object = None


@dataclass(eq=False)
class UniversityMember(User):
    member_type: MemberType = MemberType.STUDENT
    vehicles: list = field(default_factory=list, init=False)
    permits: list = field(default_factory=list, init=False)

    # Tie this vehicle to its owner. The registration rules prevent another record from
    # claiming the same plate and limit how many cars a member may keep.
    def register_vehicle(self, vehicle):
        return self.system.register_vehicle(self, vehicle)

    def switch_active_vehicle(self, vehicle_id):
        return self.system.switch_vehicle(self, vehicle_id)

    # Collect the selected car and its license document for review. Submitting the
    # request alone does not authorize the driver to park.
    def request_permit(self, vehicle_id, document):
        return self.system.request_permit(self, vehicle_id, document)

    def request_guest_pass(self, details, lot_id, automatic=False):
        return self.system.request_guest(self, details, lot_id, automatic)

    def view_fines(self):
        return [f for f in self.system.fines if f.owner is self]

    # Use the recorded balance when requesting payment. Keep the attempt identifier so
    # a retry can be recognized and a successful charge is not repeated.
    def pay_fine(self, fine_id, card, request_id=None):
        return self.system.pay_fine(self, fine_id, card, request_id)

    # Record the member's place in line for this lot. A place in the queue is different
    # from a confirmed parking space.
    def join_waitlist(self, lot_id):
        return self.system.join_waitlist(self, lot_id)

    def view_permit_status(self):
        return self.system.current_permit(self)

    def register(self, fullName, universityId, v):
        return self.system.register_member(self, fullName, universityId, v)

    def registerVehicle(self, v):
        self.register_vehicle(v)
        return True

    def switchActiveVehicle(self, vehicleId):
        self.switch_active_vehicle(vehicleId)

    def requestPermit(self, vehicleId, doc):
        return self.request_permit(vehicleId, doc)

    def requestGuestPass(self, d):
        return self.request_guest_pass(d, d.lot_id, d.automatic)

    def viewFines(self):
        return self.view_fines()

    def payFine(self, fineId, card):
        return self.pay_fine(fineId, card, card.request_id or None)

    def joinWaitlist(self, lotId):
        return self.join_waitlist(lotId)

    def viewPermitStatus(self):
        return self.view_permit_status()

    @property
    def memberType(self):
        return self.member_type

    def confirmReservation(self):
        """SD6 message 20 confirms this member's current offered reservation."""
        offers = [
            r
            for r in self.system.reservations
            if r.entry.user is self
            and r.status.value == "held"
            and self.system.now() < r.hold_expiry
        ]
        require(
            len(offers) == 1,
            "Choose one reservation explicitly when several offers exist.",
        )
        offers[0].confirm()


# Guard commands use the assigned gate when scanning or reviewing entry.
@dataclass(eq=False)
class SecurityGuard(User):
    badge_number: str = ""
    assigned_gate_id: str = ""

    def review_guest_pass(self, pass_id, approve, reason="", identity=""):
        return self.system.review_guest(self, pass_id, approve, reason, identity)

    # Check the presented guest credential before the guard uses its result. An
    # unsuccessful check must not leave a previous guest approved.
    def verify_qr(self, qr_code):
        return next(
            (
                g
                for g in self.system.guest_passes
                if g.qr_code == qr_code and g.is_valid(self.system.now())
            ),
            None,
        )

    # Let the guard explain an exception to a gate decision. The reason is part of the
    # access history.
    def manual_open(self, gate_id, plate, reason, denial_id):
        return self.system.enter(self, gate_id, plate, override=(denial_id, reason))

    def deny_entry(self, gate_id, plate, reason):
        return self.system.deny(self, gate_id, plate, reason)

    def reviewGuestPass(self, passId, approve, reason):
        self.system.review_guest(
            self, passId, approve, reason, self.system.presented_identity
        )

    def verifyQR(self, qrCode):
        self.system.verified_guest = None
        guest = self.verify_qr(qrCode)
        if guest is None:
            return False
        self.system.verified_guest = guest
        return True

    def manualOpen(self, gateId, reason):
        text(reason, "Manual review reason")
        gate = self.system.find(self.system.gates, gateId, "gate_id")
        number = gate.presented_plate
        require(number, "Present a vehicle at this gate first.")
        guest = self.system.verified_guest
        if guest and guest.details.plate == number and guest.lot is gate.lot:
            result = gate.validate_entry(self, number, guest.qr_code)
        else:
            result = self.manual_open(gateId, number, reason, gate.last_denial_id)
        require(result.granted, result.reason)

    def denyEntry(self, plate, reason):
        gate = self.system.assigned_gate(self)
        self.deny_entry(gate.gate_id, plate, reason)

    @property
    def badgeNumber(self):
        return self.badge_number

    @property
    def assignedGateId(self):
        return self.assigned_gate_id


@dataclass(eq=False)
class EnforcementOfficer(User):
    badge_number: str = ""

    # Link the recorded plate, evidence, location and published rule. These details
    # explain the charge if the driver later disputes it.
    def log_violation(self, plate, violation_type, photo, lot_id):
        return self.system.log_violation(self, plate, violation_type, photo, lot_id)

    def check_permit(self, plate, lot_id):
        return self.system.check_permit(plate, lot_id)

    def logViolation(self, plate, type, photo):
        lot = self.system.observed_lot
        require(lot is not None, "Select the observation location.")
        return self.log_violation(plate, type, photo, lot.lot_id)

    def checkPermit(self, plate):
        lot = self.system.observed_lot
        require(lot is not None, "Select the observation location.")
        return self.check_permit(plate, lot.lot_id)

    @property
    def badgeNumber(self):
        return self.badge_number


@dataclass(eq=False)
class AdministrationSystem(User):
    def approve_permit(self, permit_id, accessible_verified=False):
        return self.system.review_permit(
            self, permit_id, True, accessible_verified=accessible_verified
        )

    def reject_permit(self, permit_id, reason):
        return self.system.review_permit(self, permit_id, False, reason)

    # Apply the administrator's decision to a pending application. Accessible parking
    # needs additional confirmation before approval.
    def review_permit(self, permit_id):
        return self.system.find(self.system.permits, permit_id, "permit_id")

    def approve_guest_pass(self, pass_id):
        return self.system.review_guest(self, pass_id, True)

    def reject_guest_pass(self, pass_id, reason):
        return self.system.review_guest(self, pass_id, False, reason)

    def review_guest_pass(self, pass_id):
        return self.system.find(self.system.guest_passes, pass_id, "pass_id")

    def set_fine_amount(self, violation_type, amount):
        return self.system.set_fine_amount(self, violation_type, amount)

    # Use the requested date range to select the history that belongs in the
    # administrator's report.
    def generate_report(self, start, end):
        return self.system.generate_report(self, start, end)

    def approvePermit(self, permitId):
        self.approve_permit(permitId)

    def rejectPermit(self, permitId, reason):
        self.reject_permit(permitId, reason)

    def setFineAmount(self, type, amount):
        self.set_fine_amount(type, amount)

    def generateReport(self, from_date, to):
        """from_date represents the UML parameter 'from', a Python keyword."""
        from datetime import date, datetime, time, timezone

        if isinstance(from_date, date) and not isinstance(from_date, datetime):
            from_date = datetime.combine(from_date, time.min, timezone.utc)
        if isinstance(to, date) and not isinstance(to, datetime):
            to = datetime.combine(to, time.max, timezone.utc)
        return self.generate_report(from_date, to)

    def approveGuestPass(self, passId):
        self.approve_guest_pass(passId)

    def rejectGuestPass(self, passId, reason):
        self.reject_guest_pass(passId, reason)

    def reviewPermit(self, permitId):
        return self.review_permit(permitId)

    def reviewGuestPass(self, passId):
        return self.review_guest_pass(passId)

    @property
    def adminId(self):
        return self.user_id
