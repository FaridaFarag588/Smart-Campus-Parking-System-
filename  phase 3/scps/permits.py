# A Vehicle identifies the car. A Permit records a member's parking authorization. A GuestPass
# covers one guest visit. The methods on each record describe which events change its status and
# when it can be used.

"""Vehicle, permit and guest-pass lifecycles."""

from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4
from .values import PermitStatus, PermitType, PassStatus, require, plate, text


@dataclass(eq=False)
class Vehicle:
    plate_number: str
    make: str
    model: str
    color: str
    vehicle_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    owner: object = field(default=None, init=False, repr=False)
    is_active: bool = field(default=False, init=False)
    # The license belongs to the vehicle and survives term permit renewals.
    license_expires_at: object = field(default=None, init=False)
    license_ref: str = field(default="", init=False)
    license_status: str = field(default="missing", init=False)
    license_reviewed_by: str = field(default="", init=False)
    emergency: bool = False
    system: object = field(default=None, init=False, repr=False)

    def __post_init__(self):
        self.plate_number = plate(self.plate_number)
        self.make, self.model, self.color = (
            text(self.make, "Make"),
            text(self.model, "Model"),
            text(self.color, "Color"),
        )

    def activate(self):
        require(self.owner is not None, "Register the vehicle first.")
        self.owner.switch_active_vehicle(self.vehicle_id)

    def deactivate(self):
        require(self.owner is not None, "Register the vehicle first.")
        require(
            not self.owner.system.is_inside(self.plate_number),
            "Exit before deactivating this vehicle.",
        )
        self.is_active = False

    def matches_plate(self, value):
        return self.plate_number == plate(value)

    def is_emergency(self):
        return self.emergency

    def is_plate_unique(self, vehicles):
        return not any(
            v is not self and v.plate_number == self.plate_number for v in vehicles
        )

    def matchesPlate(self, plate):
        return self.matches_plate(plate)

    def isEmergency(self):
        return self.is_emergency()

    def isPlateUnique(self, plate):
        from .values import plate as normalize

        system = self.owner.system if self.owner else self.system
        require(
            system is not None,
            "Associate this vehicle with a ParkingSystem before checking the registry.",
        )
        number = normalize(plate)
        return not any(v.plate_number == number for v in system.vehicles)

    @property
    def vehicleId(self):
        return self.vehicle_id

    @property
    def plateNumber(self):
        return self.plate_number

    @property
    def isActive(self):
        return self.is_active


# Permit transitions control when a registered vehicle may enter.
@dataclass(eq=False)
class Permit:
    owner: object
    vehicle: Vehicle
    document_ref: str
    type: PermitType
    submitted_at: object
    permit_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    status: PermitStatus = field(default=PermitStatus.PENDING_VERIFICATION, init=False)
    qr_code: str = field(default="", init=False)
    issue_date: object = field(default=None, init=False)
    expiry_date: object = field(default=None, init=False)
    suspended_until: object = field(default=None, init=False)
    reason: str = field(default="", init=False)
    valid_in: list = field(default_factory=list, init=False, repr=False)
    accessible_verified_by: str = field(default="", init=False)
    accessible_verified_at: object = field(default=None, init=False)
    summer_proof_ref: str = field(default="", init=False)
    delay_alerted: bool = field(default=False, init=False)

    def submit(self):
        require(
            self.status == PermitStatus.PENDING_VERIFICATION,
            "Permit is already reviewed.",
        )

    def approve(self, adminId):
        require(
            self.status == PermitStatus.PENDING_VERIFICATION,
            "Only pending permits can be approved.",
        )
        from .users import AdministrationSystem

        system = self.owner.system
        actor = system.find(system.users, adminId, "user_id")
        system.authorized(actor, AdministrationSystem)
        if self.type == PermitType.ACCESSIBLE:
            require(
                bool(self.accessible_verified_by)
                and self.accessible_verified_at is not None,
                "Administration must verify accessible-parking eligibility before approval.",
            )
        system.approve_vehicle_documents(actor, self)
        zones = [lot for lot in system.lots if lot.zone_type.value == self.type.value]
        require(zones, "Configure at least one authorized parking lot before approval.")
        self.status = PermitStatus.ISSUED
        self.issue_date = self.owner.system.now()
        self.expiry_date = self.owner.system.semester_end()
        self.valid_in = zones
        self.qr_code = self.generateQR()

    def reject(self, reason):
        require(
            self.status == PermitStatus.PENDING_VERIFICATION,
            "Only pending permits can be rejected.",
        )
        self.reason = text(reason, "Rejection reason")
        self.status = PermitStatus.REJECTED

    def suspend(self, days):
        require(
            self.status in (PermitStatus.ISSUED, PermitStatus.SUSPENDED),
            "Permit cannot be suspended.",
        )
        require(days > 0, "Suspension must be positive.")
        self.status = PermitStatus.SUSPENDED
        until = self.owner.system.now() + timedelta(days=days)
        self.suspended_until = max(self.suspended_until or until, until)

    def cancel(self):
        require(
            self.status in (PermitStatus.ISSUED, PermitStatus.SUSPENDED),
            "Permit cannot be cancelled.",
        )
        self.status = PermitStatus.CANCELLED

    # Check the record against the supplied time and its current status. Callers use
    # the result to decide whether the credential can still be used.
    def is_valid(self, now=None):
        now = now or self.owner.system.now()
        if self.status in (PermitStatus.ISSUED, PermitStatus.SUSPENDED):
            if now >= self.expiry_date:
                self.status = PermitStatus.EXPIRED
            elif self.status == PermitStatus.SUSPENDED and now >= self.suspended_until:
                self.status = PermitStatus.ISSUED
                self.suspended_until = None
        return self.status == PermitStatus.ISSUED

    def get_status(self):
        self.is_valid()
        return self.status

    def get_document(self):
        return self.document_ref

    def allows(self, lot):
        return self.is_valid() and lot in self.valid_in

    def isValid(self):
        return self.is_valid()

    def getStatus(self):
        return self.get_status()

    def getDocument(self):
        from pathlib import Path

        return Path(self.document_ref)

    @property
    def permitId(self):
        return self.permit_id

    @property
    def documentRef(self):
        return self.document_ref

    @property
    def qrCode(self):
        return self.qr_code

    @property
    def issueDate(self):
        return self.issue_date

    @property
    def expiryDate(self):
        return self.expiry_date

    @property
    def validIn(self):
        return tuple(self.valid_in)

    def generateQR(self):
        require(
            self.status == PermitStatus.ISSUED, "Only issued permits have a QR code."
        )
        if not self.qr_code:
            self.qr_code = str(uuid4())
        return self.qr_code


# A guest credential is tied to the visit window and vehicle.
@dataclass(eq=False)
class GuestPass:
    host: object
    details: object
    lot: object
    submitted_at: object
    identity_hash: str
    pass_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    status: PassStatus = field(default=PassStatus.PENDING, init=False)
    qr_code: str = field(default="", init=False)
    reason: str = field(default="", init=False)
    spot: object = field(default=None, init=False, repr=False)
    delay_alerted: bool = field(default=False, init=False)
    reviewed_at: object = field(default=None, init=False)
    availability_active: bool = field(default=False, init=False)
    notifications: list = field(default_factory=list, init=False, repr=False)

    entered_at: object = field(default=None, init=False)
    exited_at: object = field(default=None, init=False)
    overstay_fine_id: str = field(default="", init=False)

    @property
    def email(self):
        return self.details.email

    def generate_qr(self):
        require(
            self.status == PassStatus.APPROVED,
            "Approve the guest pass before generating QR.",
        )
        if not self.qr_code:
            self.qr_code = str(uuid4())
        return self.qr_code

    def approve(self):
        require(
            self.status == PassStatus.PENDING,
            "Only pending guest passes can be approved.",
        )
        # Preserve the scheduled visit window supplied by the host.
        require(self.host.system.now() < self.details.valid_to,
                "The requested visit window has ended.")
        spot = self.host.system.guest_spot(
            self.lot, self.details.valid_from, self.details.valid_to
        )
        require(spot is not None, "No space is available for this window.")
        self.spot = spot
        self.status = PassStatus.APPROVED
        self.reviewed_at = self.host.system.now()
        self.availability_active = self.details.valid_from <= self.reviewed_at < self.details.valid_to
        self.generateQR()

    def reject(self, reason):
        require(
            self.status == PassStatus.PENDING,
            "Only pending guest passes can be rejected.",
        )
        self.reason = text(reason, "Rejection reason")
        self.status = PassStatus.REJECTED
        self.reviewed_at = self.host.system.now()
        self.spot = None

    # Check the record against the supplied time and its current status. Callers use
    # the result to decide whether the credential can still be used.
    def is_valid(self, now):
        if (
            self.status == PassStatus.APPROVED
            and now >= self.details.valid_to
        ):
            self.status = PassStatus.EXPIRED
        return (
            self.status == PassStatus.APPROVED
            and self.details.valid_from <= now < self.details.valid_to
        )

    # Consume the guest pass after entry so the same credential cannot admit another
    # vehicle.
    def mark_used(self):
        require(
            self.is_valid(self.host.system.now()),
            "Guest pass is invalid, expired or already used.",
        )
        self.status = PassStatus.USED
        self.entered_at = self.host.system.now()

    def get_details(self):
        return self.details

    def generateQR(self):
        return self.generate_qr()

    def isValid(self, now):
        return self.is_valid(now)

    def markUsed(self):
        self.mark_used()

    def getDetails(self):
        return self.get_details()

    @property
    def passId(self):
        return self.pass_id

    @property
    def guestEmail(self):
        return self.details.email

    @property
    def guestPlate(self):
        return self.details.plate

    @property
    def nationalId(self):
        return self.identity_hash

    @property
    def validFrom(self):
        return self.details.valid_from

    @property
    def validTo(self):
        return self.details.valid_to

    @property
    def qrCode(self):
        return self.qr_code

