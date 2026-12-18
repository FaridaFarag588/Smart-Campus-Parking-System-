# This file coordinates decisions across records. For example, allowing a car through a gate may
# affect its parking space, the access history and the availability shown to other users.
# Methods marked synchronized take turns changing shared records.

"""Application services shared by the diagram classes and console interface.

A reentrant lock serializes changes within this single-process demonstration.
External university, camera, barrier, email and payment services are simulated.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import wraps
from .uploads import store_upload, validate_file
import hashlib
import hmac
import threading
from uuid import uuid4

from .values import *
from .users import (
    UniversityMember,
    GuestUser,
    SecurityGuard,
    EnforcementOfficer,
    AdministrationSystem,
)
from .permits import Permit, GuestPass
from .parking import ParkingLot, WaitlistEntry, Reservation, Gate, AccessLog
from .violations import Fine, Payment, Violation, ViolationType, Appeal, money
from .notifications import deliver_notifications
from .policy import ParkingPolicy
from .campus_rules import CAIRO, approve_vehicle_documents, license_valid, submit_license, review_license


def synchronized(function):
    @wraps(function)
    def call(self, *args, **kwargs):
        with self.lock:
            return function(self, *args, **kwargs)

    return call


class ParkingSystem:
    def __init__(self, clock=None, policy=None):
        self.now = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.policy = policy or ParkingPolicy.load()
        self.users = []
        self.vehicles = []
        self.permits = []
        self.guest_passes = []
        self.lots = []
        self.gates = []
        self.waitlist = []
        self.reservations = []
        self.violations = []
        self.fines = []
        self.appeals = []
        self.violation_types = []
        self.access_log = AccessLog(self.now)
        self.outbox = []
        self.availability_events = []
        self.demand_events = []
        self.availability_subscribers = []
        self.delivery_errors = []
        self.offline_synced = set()
        self.offline_signing_key = __import__("secrets").token_hex(32)
        self.overflow_admissions = {}
        self.current_user = None
        self.observed_lot = None
        self.presented_identity = ""
        self.verified_guest = None
        self.guest_allocation = None
        self.registered_members = set()
        self.sso_candidate = None
        from .adapters import UniversitySSO, PaymentGateway

        self.sso = UniversitySSO()
        self.payment_gateway = PaymentGateway()
        self.qr_renderer = None
        self.upload_directory = None

    def find(self, records, value, key):
        result = next((x for x in records if getattr(x, key) == value), None)
        require(result is not None, "Record was not found.")
        return result

    def authorized(self, actor, roles):
        require(
            actor in self.users and actor.logged_in and isinstance(actor, roles),
            "Sign in with the required role.",
        )

        if isinstance(actor, UniversityMember):
            identity = self.sso.identities.get(actor.university_id)
            require(
                identity is not None and identity.enabled,
                "Campus identity is disabled.",
            )
        if isinstance(actor, GuestUser):
            require(self.now() < actor.expires_at, "Temporary guest account expired.")

    @synchronized
    def provision_user(self, user, password):
        """University-directory simulator. The console provisions fictional identities."""
        require(
            not any(u.university_id == user.university_id for u in self.users),
            "University identity already exists.",
        )
        user.set_password(password)
        user.system = self
        if (
            isinstance(user, UniversityMember)
            and user.university_id not in self.sso.identities
        ):
            self.sso.add(
                user.university_id,
                user.full_name,
                user.email,
                user.member_type,
                password,
            )
        self.users.append(user)
        return user

    @synchronized
    def authenticate(self, university_id, password):
        user = self.find(self.users, university_id, "university_id")
        if isinstance(user, GuestUser):
            require(self.now() < user.expires_at, "Temporary guest account expired.")
        if isinstance(user, UniversityMember):
            self.sso.authenticate(university_id, password)
        require(user.login(password), "Invalid university credentials.")
        self.current_user = user
        return user

    @synchronized
    def register_guest_account(self, name, address, password):
        account = GuestUser("guest-" + str(uuid4()), name, address,
                            expires_at=self.now() + timedelta(days=1))
        account.set_password(password)
        account.system = self
        account.logged_in = True
        self.users.append(account)
        self.current_user = account
        return account

    @synchronized
    def submit_guest_visit(self, account, host_email, details, lot_id):
        self.authorized(account, GuestUser)
        require(self.now() < account.expires_at, "Temporary guest account expired.")
        host_email = email(host_email).casefold()
        hosts = [u for u in self.users if isinstance(u, UniversityMember)
                 and u.email.casefold() == host_email]
        require(len(hosts) == 1, "Choose a registered university host email.")
        host = hosts[0]
        identity = self.sso.identities.get(host.university_id)
        require(identity is not None and identity.enabled, "Host campus identity is disabled.")
        details = replace(details, name=account.full_name, email=account.email)
        guest = self._build_guest(host, details, lot_id)
        guest.account = account
        # Self-submitted requests always receive human review. The host is notified
        # so administration/security can verify host contact before authorizing entry.
        self._save_guest(guest, host, False)
        account.expires_at = max(account.expires_at, guest.details.valid_to)
        return guest

    def notify(self, user, message, email_delivery=False, qr=""):
        deliver_notifications(user, message, email_delivery, qr, self.now, self.qr_renderer, self.outbox)

    @synchronized
    def add_lot(self, name, zone, capacity):
        lot = ParkingLot(name, ZoneType(zone), capacity)
        lot.system = self
        self.lots.append(lot)
        gate = Gate(lot, name + " entrance")
        self.gates.append(gate)
        self.publish(lot)
        return lot

    # Vehicle ownership and active permit selection.
    # Tie this vehicle to its owner. The registration rules prevent another record from
    # claiming the same plate and limit how many cars a member may keep.
    @synchronized
    def register_vehicle(self, user, vehicle):
        self.authorized(user, UniversityMember)
        require(len(user.vehicles) < 2, "Maximum two vehicles per member.")
        require(
            vehicle.owner is None and vehicle.is_plate_unique(self.vehicles),
            "Vehicle or plate already registered.",
        )
        require(
            not vehicle.emergency,
            "Only administration can authorize emergency vehicles.",
        )
        vehicle.system = self
        vehicle.owner = user
        vehicle.is_active = len(user.vehicles) == 0
        user.vehicles.append(vehicle)
        self.vehicles.append(vehicle)
        self.access_log._record(
            "VEHICLE_REGISTERED", vehicle.plate_number, user.user_id
        )
        return vehicle

    @synchronized
    def authorize_emergency(self, actor, vehicle_id):
        self.authorized(actor, AdministrationSystem)
        vehicle = self.find(self.vehicles, vehicle_id, "vehicle_id")
        vehicle.emergency = True
        self.access_log._record(
            "EMERGENCY_AUTHORIZED", vehicle.plate_number, actor.user_id
        )

    def is_inside(self, number):
        return number in self.overflow_admissions or any(
            s.occupied_plate == number for lot in self.lots for s in lot.spots
        )

    # Choose which of the member's cars can use their permit. Selecting a backup car
    # must not leave the previous car active too.
    @synchronized
    def switch_vehicle(self, user, vehicle_id):
        self.authorized(user, UniversityMember)
        vehicle = self.find(user.vehicles, vehicle_id, "vehicle_id")
        require(
            not any(self.is_inside(v.plate_number) for v in user.vehicles),
            "Exit before switching vehicles.",
        )
        for item in user.vehicles:
            item.is_active = item is vehicle
        return vehicle

    # Find the permit relevant to this member before deciding whether to accept a new
    # application or let a vehicle enter.
    def current_permit(self, user):
        for permit in reversed(user.permits):
            permit.is_valid()
            if (permit.status == PermitStatus.PENDING_VERIFICATION
                    and permit.expiry_date and self.now() >= permit.expiry_date):
                permit.status = PermitStatus.EXPIRED
            if permit.status in (
                PermitStatus.PENDING_VERIFICATION,
                PermitStatus.ISSUED,
                PermitStatus.SUSPENDED,
            ):
                return permit
        return None

    # Collect the selected car and its license document for review. Submitting the
    # request alone does not authorize the driver to park.
    @synchronized
    def request_permit(self, user, vehicle_id, document):
        self.authorized(user, UniversityMember)
        vehicle = self.find(user.vehicles, vehicle_id, "vehicle_id")
        require(vehicle.is_active, "Activate the vehicle before applying.")
        require(
            self.current_permit(user) is None,
            "A pending or active permit already exists.",
        )
        # A saved approved license is reused. Uploading a replacement always
        # creates a pending review, even when the old license has not expired.
        if document:
            document = str(document)
            # A supplied file is a new submission, including the same file on renewal.
            expiry = vehicle.license_expires_at
            if expiry is None or expiry <= self.now():
                expiry = self.semester_end()
            self.submit_license(user, vehicle_id, document, expiry)
        require(bool(vehicle.license_ref), "Upload a license and its expiry date first.")
        require(vehicle.license_expires_at > self.now(), "Upload an unexpired license.")
        document = vehicle.license_ref
        category = (
            PermitType.STUDENT
            if user.member_type == MemberType.STUDENT
            else PermitType.FACULTY_STAFF
        )
        permit = Permit(user, vehicle, document, category, self.now())
        permit.expiry_date = self.semester_end()
        self.permits.append(permit)
        user.permits.append(permit)
        self.notify(
            user, "Your request has been received and will be reviewed within 24 hours."
        )
        return permit

    # License operations live together. These wrappers share the same lock as
    # gate entry, so approval and a gate decision cannot change the car at once.
    license_valid = staticmethod(license_valid)
    approve_vehicle_documents = approve_vehicle_documents
    submit_license = synchronized(submit_license)
    review_license = synchronized(review_license)

    @synchronized
    def submit_summer_proof(self, user, permit_id, document):
        self.authorized(user, UniversityMember)
        permit = self.find(user.permits, permit_id, "permit_id")
        require(permit.status == PermitStatus.PENDING_VERIFICATION,
                "Upload enrollment proof before the permit is reviewed.")
        permit.summer_proof_ref = self.keep_file(document)
        return permit

    def semester_end(self):
        now = self.now().astimezone(CAIRO)
        for year in (now.year, now.year + 1):
            for month in self.policy.semester_boundary_months:
                boundary = datetime(year, month, 1, tzinfo=CAIRO)
                if boundary > now:
                    return boundary.astimezone(timezone.utc)
        raise ParkingError("No future semester boundary is configured.")

    # Apply the administrator's decision to a pending application. Accessible parking
    # needs additional confirmation before approval.
    @synchronized
    def review_permit(
        self, actor, permit_id, approve, reason="", accessible_verified=False
    ):
        self.authorized(actor, AdministrationSystem)
        permit = self.find(self.permits, permit_id, "permit_id")
        if approve:
            require(
                permit.status == PermitStatus.PENDING_VERIFICATION,
                "Only pending permits can be approved.",
            )
            validate_file(permit.getDocument())
            if accessible_verified:
                require(
                    any(l.zone_type == ZoneType.ACCESSIBLE for l in self.lots),
                    "Configure an accessible lot first.",
                )
                permit.type = PermitType.ACCESSIBLE
                permit.accessible_verified_by = actor.user_id
                permit.accessible_verified_at = self.now()
            permit.approve(actor.user_id)
        else:
            permit.reject(reason)
        self.access_log._record(
            "PERMIT_" + permit.status.value.upper(),
            permit.vehicle.plate_number,
            actor.user_id,
            reason,
        )
        self.notify(permit.owner, "Permit " + permit.status.value, True, permit.qr_code)
        return permit

    # An empty space can already belong to an arriving guest or a member with a
    # reservation. Exclude those commitments when calculating what can still be
    # offered.
    def free_spots(self, lot, now=None):
        now = now or self.now()
        reserved = {
            r.spot.spot_id
            for r in self.reservations
            if r.entry.lot is lot
            and r.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
            and now < r.hold_expiry
        }
        reserved.update(
            g.spot.spot_id
            for g in self.guest_passes
            if g.lot is lot
            and g.spot
            and g.status == PassStatus.APPROVED
            and g.details.valid_from <= now < g.details.valid_to
        )
        return [
            s
            for s in lot.spots
            if not s.is_occupied
            and s.spot_id not in reserved
            and (not s.is_accessible or lot.zone_type == ZoneType.ACCESSIBLE)
        ]

    def subscribe_availability(self, callback):
        require(callable(callback), "Availability subscriber must be callable.")
        self.availability_subscribers.append(callback)

    # Tell each subscriber the lot's new availability. A problem delivering one update
    # should not prevent the parking decision itself.
    def publish(self, lot):
        event = (self.now(), lot.lot_id, lot.get_availability())
        self.availability_events.append(event)
        waiting = sum(e.active and e.lot is lot for e in self.waitlist)
        demand = lot.total_capacity - event[2] + waiting
        self.demand_events.append((event[0], lot.lot_id, demand))
        for callback in tuple(self.availability_subscribers):
            try:
                callback(event)
            except Exception as error:
                self.delivery_errors.append(str(error))

    # Turn the supplied identity reference into a value the system can compare later
    # without keeping the original reference in plain text.
    def identity_hash(self, value):
        return hashlib.sha256(text(value, "Identity reference").encode()).hexdigest()

    # Check availability over the whole guest visit.
    def guest_spot(self, lot, start, end):
        blocked = {
            g.spot.spot_id
            for g in self.guest_passes
            if g.lot is lot
            and g.spot
            and g.status == PassStatus.APPROVED
            and g.details.valid_from < end
            and start < g.details.valid_to
        }
        return next(
            (
                s
                for s in lot.spots
                if not s.is_occupied
                and not s.is_accessible
                and s.spot_id not in blocked
            ),
            None,
        )

    # Build a visit for the dates, guest and lot supplied by the host. The automatic
    # approval path must also satisfy the trusted-host rules.
    @synchronized
    def request_guest(self, host, details, lot_id, automatic=False):
        self.authorized(host, UniversityMember)
        guest = self._build_guest(host, details, lot_id)
        return self._save_guest(guest, host, automatic)

    def _build_guest(self, host, details, lot_id):
        lot = self.find(self.lots, lot_id, "lot_id")
        require(lot.zone_type == ZoneType.VISITOR, "Choose a visitor lot.")
        start, end = instant(details.valid_from), instant(details.valid_to)
        require(
            start < end and end > self.now() and end - start <= timedelta(days=1),
            "Enter a valid guest visit window of at most 24 hours.",
        )
        identity_hash = self.identity_hash(details.national_id)
        details = replace(
            details,
            name=text(details.name, "Guest name"),
            email=email(details.email),
            plate=plate(details.plate),
            national_id="",
            purpose=text(details.purpose, "Purpose"),
            valid_from=start,
            valid_to=end,
            make=text(details.make, "Guest vehicle make"),
            model=text(details.model, "Guest vehicle model"),
            color=text(details.color, "Guest vehicle color"),
        )
        require(
            self.guest_spot(lot, start, end) is not None,
            "No space is available for this visit.",
        )
        # Store an identity hash, never the submitted identity reference.
        guest = GuestPass(host, details, lot, self.now(), identity_hash)
        return guest

    def _save_guest(self, guest, host, automatic):
        require(bool(guest.identity_hash), "Identity reference is required.")
        self.guest_passes.append(guest)
        previous_visit = any(
            g.host is host
            and g.entered_at is not None
            and g.exited_at is not None
            for g in self.guest_passes
        )
        outstanding_fine = any(
            f.owner is host
            and f.status
            in (FineStatus.UNPAID, FineStatus.OVERDUE, FineStatus.UNDER_REVIEW)
            for f in self.fines
        )
        trusted = (
            host.member_type.value in self.policy.auto_guest_roles
            and (previous_visit or not self.policy.auto_guest_require_previous_visit)
            and (not outstanding_fine or not self.policy.auto_guest_require_clear_fines)
        )
        if automatic and trusted:
            self._approve_guest(guest)
            self.access_log._record(
                "GUEST_AUTO_APPROVED",
                guest.details.plate,
                host.user_id,
                lot_id=guest.lot.lot_id,
            )
        else:
            self.notify(host, "Guest request under review.", True)
        return guest

    def _approve_guest(self, guest):
        require(self.guest_spot(guest.lot, guest.details.valid_from, guest.details.valid_to) is not None,
                "No space is available for the requested visit window.")
        guest.approve()
        self.notify(guest, "Your guest pass is approved.", True, guest.qr_code)
        self.notify(guest.host, "Guest pass approved.", True, guest.qr_code)
        self.publish(guest.lot)

    # Record who reviewed the visit and why. Approval must still respect the visit
    # details and the space available at review time.
    @synchronized
    def review_guest(self, actor, pass_id, approve, reason="", identity=""):
        self.authorized(actor, (AdministrationSystem, SecurityGuard))
        guest = self.find(self.guest_passes, pass_id, "pass_id")
        require(
            guest.status == PassStatus.PENDING,
            "Guest request is no longer pending.",
        )
        if isinstance(actor, SecurityGuard):
            if approve:
                require(
                    hmac.compare_digest(
                        self.identity_hash(identity), guest.identity_hash
                    ),
                    "Identity does not match.",
                )
        if approve:
            self._approve_guest(guest)
        else:
            guest.reject(reason)
            self.notify(guest.host, "Guest request rejected. " + reason, True)
        self.access_log._record(
            "GUEST_" + guest.status.value.upper(),
            guest.details.plate,
            actor.user_id,
            reason,
            guest.lot.lot_id,
        )
        return guest

    def check_permit(self, number, lot_id):
        vehicle = next(
            (
                v
                for v in self.vehicles
                if v.plate_number == plate(number) and v.is_active
            ),
            None,
        )
        lot = self.find(self.lots, lot_id, "lot_id")
        permit = self.current_permit(vehicle.owner) if vehicle else None
        return bool(permit and permit.allows(lot))

    def decision(self, gate, actor, number, granted, reason, event="ENTRY"):
        log = self.access_log._record(
            event + ("_GRANTED" if granted else "_DENIED"),
            number,
            actor.user_id,
            reason,
            gate.lot.lot_id,
            gate.gate_id,
        )
        if not granted and event == "ENTRY":
            gate.last_denial_id = log.log_id
            self.notify(actor, f"Manual review required for {number}: {reason}")
        if granted:
            gate.open_barrier()
        else:
            gate.close_barrier()
        self.publish(gate.lot)
        return AccessDecision(granted, reason, log.log_id)

    @synchronized
    def enter(self, actor, gate_id, number, qr_code="", override=None):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        gate = self.find(self.gates, gate_id, "gate_id")
        number = plate(number)
        gate.close_barrier()
        gate.presented_plate = number
        self.tick()
        # The disconnected gate must use its cached information. It cannot ask the central
        # system to verify a guest or a manual override.
        if not gate.is_online:
            require(
                not qr_code and not override,
                "Guest and manual entry require an online gate.",
            )
            return self.offline_enter(gate, actor, number)
        if self.is_inside(number):
            return self.decision(
                gate, actor, number, False, "Vehicle is already inside."
            )
        vehicle = next((v for v in self.vehicles if v.plate_number == number), None)
        permit = self.current_permit(vehicle.owner) if vehicle and vehicle.is_active else None
        member_qr = bool(qr_code and permit and permit.qr_code == qr_code)
        guest = None
        hold = None
        spot = None
        reason = "No valid permit. Manual review required."
        # A guard can override a particular earlier denial. Match the plate and lot to that
        # denial and record the justification so the decision can be reviewed.
        if override:
            denial_id, justification = override
            text(justification, "Override reason")
            denial = self.find(self.access_log.entries, denial_id, "log_id")
            require(
                denial.event_type == "ENTRY_DENIED"
                and denial.plate_number == number
                and denial.lot_id == gate.lot.lot_id,
                "Select the matching entry denial.",
            )
            require(
                not any(
                    e.reason.startswith("Override " + denial_id + " ")
                    for e in self.access_log.entries
                ),
                "Denial already reviewed.",
            )
            spot = next(iter(self.free_spots(gate.lot)), None)
            reason = "Override " + denial_id + " " + justification
        # An authorized emergency vehicle may enter a full lot. Track overflow separately so an
        # occupied space is never allocated twice.
        elif vehicle and vehicle.emergency:
            spot = next(iter(self.free_spots(gate.lot)), None)
            if spot:
                spot.occupy_for(number)
            else:
                self.overflow_admissions[number] = gate.lot.lot_id
            return self.decision(
                gate, actor, number, True, "Verified emergency vehicle.", "EMERGENCY"
            )
        # A guest must present the pass for this vehicle and lot. A token from a different visit
        # cannot authorize this entry.
        elif qr_code and not member_qr:
            guest = next(
                (
                    g
                    for g in self.guest_passes
                    if g.qr_code == qr_code
                    and g.lot is gate.lot
                    and g.details.plate == number
                    and g.is_valid(self.now())
                ),
                None,
            )
            if guest and not guest.spot.is_occupied:
                spot, reason = guest.spot, "One-use guest pass verified."
        elif (
            vehicle and vehicle.is_active and self.check_permit(number, gate.lot.lot_id)
        ):
            hold = next(
                (
                    r
                    for r in self.reservations
                    if r.entry.user is vehicle.owner
                    and r.entry.lot is gate.lot
                    and r.status == ReservationStatus.CONFIRMED
                    and self.now() < r.hold_expiry
                ),
                None,
            )
            spot = (
                hold.spot
                if hold and not hold.spot.is_occupied
                else next(iter(self.free_spots(gate.lot)), None)
            )
            reason = "Permit QR verified." if member_qr else "Permit verified."
        if spot is None:
            return self.decision(
                gate,
                actor,
                number,
                False,
                "Lot full or no eligible space."
                if (override or self.check_permit(number, gate.lot.lot_id))
                else reason,
            )
        spot.occupy_for(number)
        if hold and spot is hold.spot:
            hold.status = ReservationStatus.USED
        if guest:
            guest.mark_used()
        return self.decision(gate, actor, number, True, reason)

    @synchronized
    def exit(self, actor, gate_id, number):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        gate = self.find(self.gates, gate_id, "gate_id")
        number = plate(number)
        self.tick()
        # The disconnected gate must use its cached information. It cannot ask the central
        # system to verify a guest or a manual override.
        if not gate.is_online:
            return self.offline_exit(gate, actor, number)
        spot = next((s for s in gate.lot.spots if s.occupied_plate == number), None)
        overflow = self.overflow_admissions.get(number) == gate.lot.lot_id
        if overflow:
            del self.overflow_admissions[number]
        if spot:
            for guest in self.guest_passes:
                if guest.spot is spot and guest.entered_at and not guest.exited_at:
                    guest.exited_at = self.now()
                    guest.status = PassStatus.EXPIRED
            spot.free()
            self.process_waitlist(gate.lot)
        result = self.decision(
            gate,
            actor,
            number,
            spot is not None or overflow,
            "Exit recorded." if spot or overflow else "No recorded entry.",
            "EXIT",
        )
        return result

    @synchronized
    def deny(self, actor, gate_id, number, reason):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        gate = self.find(self.gates, gate_id, "gate_id")
        return self.decision(
            gate, actor, plate(number), False, text(reason, "Refusal reason"), "MANUAL"
        )

    # Apply a sensor observation to the specific space it describes. The updated count
    # can then be shown to people watching the lot.
    @synchronized
    def update_occupancy(self, lot_id, spot_id, occupied, observed_at=None):
        require(type(occupied) is bool, "Sensor reading must be true or false.")
        lot = self.find(self.lots, lot_id, "lot_id")
        spot = self.find(lot.spots, spot_id, "spot_id")
        explicit_timestamp = observed_at is not None
        observed_at = instant(observed_at or self.now())
        require(observed_at <= self.now(), "Sensor time cannot be in the future.")
        if spot.sensor_time:
            require(observed_at >= spot.sensor_time, "Stale sensor observation.")
            if observed_at == spot.sensor_time and explicit_timestamp:
                require(
                    spot.sensor_occupied == occupied, "Conflicting sensor observation."
                )
                return
        spot.sensor_time, spot.sensor_occupied = observed_at, occupied
        # A free sensor observation never erases a separately recorded gate entry.
        self.process_waitlist(lot)
        self.publish(lot)

    @synchronized
    def correct_occupancy(self, actor, lot_id, spot_id, occupied, reason):
        """Apply an audited manual correction as required by elicitation section 3."""
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        require(type(occupied) is bool, "Occupancy must be true or false.")
        reason = text(reason, "Correction reason")
        lot = self.find(self.lots, lot_id, "lot_id")
        spot = self.find(lot.spots, spot_id, "spot_id")
        previous = spot.is_occupied
        number = spot.occupied_plate
        if not occupied:
            for guest in self.guest_passes:
                if guest.spot is spot and guest.entered_at and not guest.exited_at:
                    guest.exited_at = self.now()
                    guest.status = PassStatus.EXPIRED
            spot.free()
        spot.sensor_occupied = occupied
        spot.sensor_time = self.now()
        self.access_log._record(
            "OCCUPANCY_CORRECTED", number, actor.user_id,
            f"Spot {spot.spot_number}: {previous} -> {occupied}. {reason}",
            lot.lot_id,
        )
        self.process_waitlist(lot)
        self.publish(lot)

    @synchronized
    def correct_gate_record(self, actor, log_id, corrected_plate, reason):
        """Correct a historical gate plate while retaining the full amendment trail."""
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        entry = self.find(self.access_log.entries, log_id, "log_id")
        require(bool(entry.gate_id), "Select an original gate record.")
        reason = text(reason, "Correction reason")
        number = plate(corrected_plate)
        previous = entry.plate_number
        self.access_log._record(
            "GATE_RECORD_CORRECTED", number, actor.user_id,
            f"Record {entry.log_id}: {previous} -> {number}. {reason}",
            entry.lot_id, entry.gate_id,
        )
        entry.plate_number = number

    # Allocate spaces in queue order and expire unconfirmed offers.
    # Record the member's place in line for this lot. A place in the queue is different
    # from a confirmed parking space.
    @synchronized
    def join_waitlist(self, user, lot_id):
        self.authorized(user, UniversityMember)
        self.tick()
        lot = self.find(self.lots, lot_id, "lot_id")
        permit = self.current_permit(user)
        require(
            permit and permit.allows(lot), "Your permit does not authorize this zone."
        )
        require(lot.is_full(), "Spaces are available. The waitlist is closed.")
        require(
            not any(
                e.user is user and e.lot is lot and e.active for e in self.waitlist
            ),
            "Already queued.",
        )
        require(
            not any(
                r.entry.user is user
                and r.entry.lot is lot
                and r.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
                and self.now() < r.hold_expiry
                for r in self.reservations
            ),
            "A reservation already exists.",
        )
        entry = WaitlistEntry(user, lot, self.now())
        entry.enqueue()
        self.notify(user, f"You joined {lot.name}, position {entry.get_position()}.")
        self.publish(lot)
        return entry

    # Create a temporary hold. The member has a limited time to accept before someone
    # else can be offered the space.
    def offer_space(self, lot, user):
        entry = next((e for e in self.waitlist if e.lot is lot and e.active), None)
        require(
            entry and entry.user is user, "Offer must go to the first queued member."
        )
        spot = next(iter(self.free_spots(lot)), None)
        require(spot is not None, "No available space.")
        entry.remove()
        start = self.now()
        reservation = Reservation(entry, spot, start, start + timedelta(minutes=10))
        self.reservations.append(reservation)
        self.notify(
            user, f"A space is available at {lot.name}. Confirm within ten minutes."
        )
        self.publish(lot)
        return reservation

    # When space becomes available, consider waiting members in arrival order so the
    # next offer goes to the correct person.
    def process_waitlist(self, lot):
        for entry in self.waitlist:
            if entry.lot is not lot or not entry.active:
                continue
            permit = self.current_permit(entry.user)
            if not permit or not permit.allows(lot):
                entry.remove()
                self.notify(
                    entry.user, "Waitlist cleared because your permit is ineligible."
                )
                continue
            if not self.free_spots(lot):
                break
            self.offer_space(lot, entry.user)

    # Make sure the offer belongs to this member and is still usable before confirming
    # it.
    @synchronized
    def confirm_reservation(self, user, reservation_id):
        self.authorized(user, UniversityMember)
        self.tick()
        reservation = self.find(self.reservations, reservation_id, "reservation_id")
        require(
            reservation.entry.user is user, "Reservation belongs to another member."
        )
        require(
            reservation.status == ReservationStatus.HELD,
            "Offer is no longer available.",
        )
        permit = self.current_permit(user)
        require(
            permit
            and permit.allows(reservation.entry.lot)
            and not reservation.spot.is_occupied,
            "Permit or space is no longer eligible.",
        )
        reservation.status = ReservationStatus.CONFIRMED
        self.notify(
            user,
            f"Confirmed {reservation.entry.lot.name}, space {reservation.spot.spot_number}, starting {reservation.start_time.isoformat()}.",
        )
        return reservation

    # Release the space tied to this reservation so waiting members can be considered
    # again.
    @synchronized
    def cancel_reservation(self, user, reservation_id):
        self.authorized(user, UniversityMember)
        reservation = self.find(self.reservations, reservation_id, "reservation_id")
        require(
            reservation.entry.user is user, "Reservation belongs to another member."
        )
        require(
            reservation.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED),
            "Reservation is no longer active.",
        )
        reservation.status = ReservationStatus.CANCELLED
        self.process_waitlist(reservation.entry.lot)
        self.publish(reservation.entry.lot)

    # Link the recorded plate, evidence, location and published rule. These details
    # explain the charge if the driver later disputes it.
    @synchronized
    def log_violation(self, actor, number, violation_type, photo, lot_id):
        self.authorized(actor, (EnforcementOfficer, AdministrationSystem))
        require(
            isinstance(violation_type, ViolationType),
            "Select a published violation type.",
        )
        violation_type = self.find(self.violation_types, violation_type.code, "code")
        photo = self.keep_file(photo, image=True)
        lot = self.find(self.lots, lot_id, "lot_id")
        number = plate(number)
        vehicle = next((v for v in self.vehicles if v.plate_number == number), None)
        guest = next(
            (
                g
                for g in self.guest_passes
                if g.details.plate == number
                and g.lot is lot
                and g.status == PassStatus.USED
                and g.entered_at is not None
                and g.exited_at is None
            ),
            None,
        )
        owner = vehicle.owner if vehicle else guest.host if guest else None
        violation = Violation(
            number, violation_type, photo, self.now(), actor, lot, owner
        )
        self.violations.append(violation)
        self.access_log._record(
            "VIOLATION_RECORDED", number, actor.user_id, violation_type.code, lot_id
        )
        if owner is None:
            for guard in self.users:
                if isinstance(guard, SecurityGuard):
                    self.notify(guard, "Unregistered vehicle citation: " + number)
            return violation
        fine = Fine(owner, violation, self.now())
        self.fines.append(fine)
        count = sum(
            f.owner is owner and f.status != FineStatus.CANCELLED for f in self.fines
        )
        permit = self.current_permit(owner)
        if (
            permit
            and permit.status in (PermitStatus.ISSUED, PermitStatus.SUSPENDED)
            and count >= 3
        ):
            permit.cancel() if count >= 5 else permit.suspend(14)
        fine.notify_owner()
        return violation

    @synchronized
    def set_fine_amount(self, actor, rule, amount):
        self.authorized(actor, AdministrationSystem)
        rule = self.find(self.violation_types, rule.code, "code")
        rule.amount = money(amount)
        self.access_log._record(
            "FINE_RATE_CHANGED", "", actor.user_id, f"{rule.code}: {rule.amount}"
        )

    # Use the recorded balance when requesting payment. Keep the attempt identifier so
    # a retry can be recognized and a successful charge is not repeated.
    @synchronized
    def pay_fine(self, user, fine_id, card, request_id=None):
        self.authorized(user, UniversityMember)
        fine = self.find(self.fines, fine_id, "fine_id")
        require(fine.owner is user, "Fine belongs to another member.")
        request_id = request_id or str(uuid4())
        previous = next((p for p in fine.payments if p.request_id == request_id), None)
        if previous:
            return previous
        require(
            fine.status in (FineStatus.UNPAID, FineStatus.OVERDUE),
            "Fine cannot be paid.",
        )
        require(
            card.token in ("approve", "decline", "error"),
            "Use approve, decline or error.",
        )
        payment = Payment(fine, fine.amount, request_id)
        payment.process(card)
        fine.payments.append(payment)
        self.access_log._record(
            "PAYMENT_" + payment.status.value.upper(),
            fine.violation.plate_number,
            user.user_id,
        )
        if payment.status == PaymentStatus.SUCCESS:
            fine.mark_paid()
            self.notify(user, payment.generate_receipt(), True)
        return payment

    @synchronized
    def appeal_fine(self, user, fine_id, statement):
        self.authorized(user, UniversityMember)
        fine = self.find(self.fines, fine_id, "fine_id")
        require(
            fine.owner is user
            and fine.status in (FineStatus.UNPAID, FineStatus.OVERDUE),
            "Fine is ineligible for appeal.",
        )
        require(
            self.now() <= fine.issue_date + timedelta(days=14),
            "The 14-day appeal window ended.",
        )
        require(
            not any(a.fine is fine for a in self.appeals), "An appeal already exists."
        )
        appeal = Appeal(fine, text(statement, "Statement"), self.now())
        fine.status = FineStatus.UNDER_REVIEW
        self.appeals.append(appeal)
        return appeal

    # Apply the reviewer's decision to the disputed charge and leave a record of the
    # reason.
    @synchronized
    def review_appeal(self, actor, appeal_id, decision, reason, amount=None):
        self.authorized(actor, AdministrationSystem)
        appeal = self.find(self.appeals, appeal_id, "appeal_id")
        require(not appeal.decision, "Appeal already reviewed.")
        require(
            decision in ("reject", "cancel", "reduce"),
            "Choose reject, cancel or reduce.",
        )
        reason = text(reason, "Decision reason")
        fine = appeal.fine
        if decision == "reduce":
            amount = money(amount)
            require(
                0 < amount < fine.amount,
                "Reduced amount must be positive and below the fine.",
            )
            fine.amount = amount
        fine.status = (
            FineStatus.CANCELLED if decision == "cancel" else FineStatus.UNPAID
        )
        appeal.decision, appeal.reason = decision, reason
        self.tick()
        self.notify(fine.owner, "Appeal decision: " + reason, True)

    # Cache, sign and replay offline gate decisions.
    # Before disconnecting, give this operator a limited snapshot of allowed vehicles
    # and capacity. The cache expires so old approvals cannot be used indefinitely.
    @synchronized
    def prepare_offline(self, gate, actor):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        require(gate.is_online, "Prepare the cache while online.")
        require(
            not gate.offline_events,
            "Synchronize queued events before replacing the cache.",
        )
        gate.cached_permits = {
            v.plate_number: self.current_permit(v.owner).expiry_date
            for v in self.vehicles
            if v.is_active and self.check_permit(v.plate_number, gate.lot.lot_id)
        }
        gate.cached_admitted = {
            spot.occupied_plate for spot in gate.lot.spots if spot.occupied_plate
        }
        gate.cached_capacity = len(gate.cached_admitted) + len(
            self.free_spots(gate.lot)
        )
        gate.cache_expiry = self.now() + timedelta(
            minutes=self.policy.offline_cache_minutes
        )
        gate.cache_id = str(uuid4())
        gate.cache_owner_id = actor.user_id

    # Create a verification value from the recorded event. Replay compares this value
    # before trusting an event from a disconnected gate.
    def offline_signature(self, gate, record):
        import json

        message = json.dumps(
            [
                gate.gate_id,
                gate.cache_id,
                record["id"],
                record["direction"],
                record["plate"],
                record["time"].isoformat(),
                record["granted"],
            ],
            separators=(",", ":"),
        ).encode()
        return hmac.new(
            bytes.fromhex(self.offline_signing_key), message, hashlib.sha256
        ).hexdigest()

    def offline_record(self, gate, actor, number, direction, granted, reason):
        require(
            actor.user_id == gate.cache_owner_id,
            "Offline cache belongs to another operator.",
        )
        record = {
            "id": str(uuid4()),
            "direction": direction,
            "plate": number,
            "time": self.now(),
            "granted": granted,
        }
        record["signature"] = self.offline_signature(gate, record)
        gate.offline_events.append(record)
        gate.open_barrier() if granted else gate.close_barrier()
        return AccessDecision(granted, reason, record["id"])

    def offline_enter(self, gate, actor, number):
        if not gate.cache_owner_id:
            # A denial can be queued without issuing any entry authorization.
            gate.cache_owner_id = actor.user_id
            gate.cache_id = str(uuid4())
        require(
            actor.user_id == gate.cache_owner_id,
            "Offline cache belongs to another operator.",
        )
        eligible = (
            gate.cache_expiry
            and self.now() < gate.cache_expiry
            and number in gate.cached_permits
            and self.now() < gate.cached_permits[number]
        )
        granted = bool(
            eligible
            and len(gate.cached_admitted) < gate.cached_capacity
            and number not in gate.cached_admitted
        )
        if granted:
            gate.cached_admitted.add(number)
        return self.offline_record(
            gate,
            actor,
            number,
            "entry",
            granted,
            "Time-limited offline cache decision."
            if gate.cache_expiry
            else "Offline cache unavailable. Manual security review required.",
        )

    # Only a vehicle admitted in the local record can leave through the offline exit
    # path. Queue the result for the central log.
    def offline_exit(self, gate, actor, number):
        require(
            actor.user_id == gate.cache_owner_id,
            "Offline cache belongs to another operator.",
        )
        granted = number in gate.cached_admitted
        if granted:
            gate.cached_admitted.remove(number)
        return self.offline_record(
            gate,
            actor,
            number,
            "exit",
            granted,
            "Offline exit recorded." if granted else "No cached entry.",
        )

    @synchronized
    def sync_offline(self, gate, actor):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        require(gate.is_online, "Reconnect before synchronization.")
        require(
            actor.user_id == gate.cache_owner_id,
            "Synchronize using the operator who issued this cache.",
        )
        # Check every queued event before applying the first one. A damaged signature leaves the
        # queue available for review.
        for record in gate.offline_events:
            require(
                hmac.compare_digest(
                    record["signature"], self.offline_signature(gate, record)
                ),
                "Offline event signature is invalid. Queue has been preserved.",
            )
            require(record["time"] <= self.now(), "Offline event is in the future.")
        count = 0
        # Replay verified events against current capacity. An event already processed on a
        # previous attempt must not occupy a second space.
        for record in list(gate.offline_events):
            if record["id"] in self.offline_synced:
                continue
            if record["granted"]:
                if record["direction"] == "entry":
                    applied = self.enter(actor, gate.gate_id, record["plate"])
                else:
                    applied = self.exit(actor, gate.gate_id, record["plate"])
                if not applied.granted:
                    gate.sync_conflicts.append(record["id"])
                    self.access_log._record(
                        "OFFLINE_RECONCILIATION_REQUIRED",
                        record["plate"],
                        actor.user_id,
                        applied.reason,
                        gate.lot.lot_id,
                    )
            self.access_log._record(
                "OFFLINE_SYNC",
                record["plate"],
                actor.user_id,
                f"{record['id']} {record['direction']} granted={record['granted']} at {record['time'].isoformat()}",
                gate.lot.lot_id,
            )
            self.offline_synced.add(record["id"])
            count += 1
        gate.offline_events.clear()
        return count

    # Apply time-based transitions using the model clock.
    # Time can change a record without a menu choice. Check barrier timers, application
    # delays, reservations and unpaid fines against the same clock.
    @synchronized
    def tick(self):
        now = self.now()
        for gate in self.gates:
            if (
                gate.barrier_open
                and gate.opened_at
                and now >= gate.opened_at + timedelta(seconds=3)
            ):
                gate.close_barrier()
        for permit in self.permits:
            permit.is_valid(now)
            if (
                permit.status == PermitStatus.PENDING_VERIFICATION
                and not permit.delay_alerted
                and now >= permit.submitted_at + timedelta(hours=24)
            ):
                permit.delay_alerted = True
                self.alert_administration("Permit review overdue: " + permit.permit_id)
        for guest in self.guest_passes:
            previous = guest.status
            guest.is_valid(now)
            active = (guest.status == PassStatus.APPROVED
                      and guest.details.valid_from <= now < guest.details.valid_to)
            changed = active != guest.availability_active
            guest.availability_active = active
            if previous != guest.status or changed:
                self.publish(guest.lot)
            if (
                guest.reviewed_at is None
                and not guest.delay_alerted
                and now >= guest.submitted_at + timedelta(hours=24)
            ):
                guest.delay_alerted = True
                self.alert_administration("Guest review overdue: " + guest.pass_id)
        for reservation in self.reservations:
            was_active = reservation.status in (
                ReservationStatus.HELD,
                ReservationStatus.CONFIRMED,
            )
            if reservation.is_expired(now) and was_active:
                self.notify(reservation.entry.user, "Reservation expired.")
                self.publish(reservation.entry.lot)
        for fine in self.fines:
            if fine.status == FineStatus.UNPAID and now >= fine.due_at:
                fine.status = FineStatus.OVERDUE
                if not fine.overdue_penalty_applied:
                    fine.overdue_penalty_applied = True
                    permit = self.current_permit(fine.owner)
                    if permit and permit.status in (
                        PermitStatus.ISSUED,
                        PermitStatus.SUSPENDED,
                    ):
                        permit.suspend(self.policy.overdue_suspension_days)
        for lot in self.lots:
            self.process_waitlist(lot)

    def alert_administration(self, message):
        for user in self.users:
            if isinstance(user, AdministrationSystem):
                self.notify(user, message)

    # Use the requested date range to select the history that belongs in the
    # administrator's report.
    @synchronized
    def generate_report(self, actor, start, end):
        self.authorized(actor, AdministrationSystem)
        entries = self.access_log.query(instant(start), instant(end))
        rows = [
            "SCPS operations report",
            f"From {start.astimezone(CAIRO).isoformat()} through {end.astimezone(CAIRO).isoformat()}",
        ]
        rows.extend(
            f"{lot.name}: {lot.get_availability()}/{lot.total_capacity} available"
            for lot in self.lots
        )
        for lot in self.lots:
            observations = [event for event in self.availability_events
                            if event[1] == lot.lot_id and start <= event[0] <= end]
            if observations:
                peak = min(observations, key=lambda event: event[2])
                committed = lot.total_capacity - peak[2]
                rows.append(
                    f"{lot.name}: observed peak committed capacity {committed}/{lot.total_capacity} "
                    f"({100 * committed / lot.total_capacity:.1f}%) "
                    f"at {peak[0].astimezone(CAIRO).isoformat()}"
                )
            demand = [event for event in self.demand_events
                      if event[1] == lot.lot_id and start <= event[0] <= end]
            if demand:
                peak_demand = max(demand, key=lambda event: event[2])
                rows.append(f"{lot.name}: observed peak demand including waitlist "
                            f"{peak_demand[2]} vehicles at "
                            f"{peak_demand[0].astimezone(CAIRO).isoformat()}")
        rows.extend(
            f"{e.timestamp.astimezone(CAIRO).isoformat()} | {e.event_type} | {e.plate_number} | {e.reason}"
            for e in entries
        )
        return "\n".join(rows)

    # Connect the authenticated university identity to its local parking profile and
    # first vehicle. The checks come before committing the registration.
    @synchronized
    def register_member(self, user, fullName, universityId, v):
        require(
            user.system is self and user.logged_in,
            "Authenticate via SSO before registering.",
        )
        identity = self.sso.identities.get(universityId)
        require(
            identity is not None
            and identity.enabled
            and user.university_id == universityId,
            "University ID does not match the authenticated SSO identity.",
        )
        require(
            user.user_id not in self.registered_members and not user.vehicles,
            "Member is already registered.",
        )
        name = text(fullName, "Full name")
        import json

        require(
            user.validate(json.dumps({"fullName": name, "universityId": universityId})),
            "Registration fields do not match the university identity.",
        )
        v.system = self
        require(
            v.owner is None and v.isPlateUnique(v.plateNumber) and not v.emergency,
            "Vehicle is invalid or already registered.",
        )
        if user not in self.users:
            require(
                not any(u.university_id == universityId for u in self.users),
                "Profile already exists.",
            )
            self.users.append(user)
        self.register_vehicle(user, v)
        user.full_name = name
        self.registered_members.add(user.user_id)
        self.access_log._record("MEMBER_REGISTERED", v.plate_number, user.user_id)
        self.notify(user, "Registration Successful")
        return True

    def assigned_gate(self, actor):
        if actor.assigned_gate_id:
            return self.find(self.gates, actor.assigned_gate_id, "gate_id")
        require(len(self.gates) == 1, "Assign a gate before this operation.")
        return self.gates[0]

    @synchronized
    def assign_zones(self, actor, permit_id, lot_ids):
        self.authorized(actor, AdministrationSystem)
        permit = self.find(self.permits, permit_id, "permit_id")
        lots = [self.find(self.lots, key, "lot_id") for key in lot_ids]
        require(
            lots and all(l.zone_type.value == permit.type.value for l in lots),
            "Assign eligible lots matching the verified permit type.",
        )
        permit.valid_in = list(dict.fromkeys(lots))
        self.access_log._record(
            "PERMIT_ZONES_ASSIGNED", permit.vehicle.plate_number, actor.user_id
        )

    @synchronized
    def hold_specific_space(self, lot, spot_id, minutes):
        if self.guest_allocation is not None:
            guest = self.guest_allocation
            require(
                guest.lot is lot and guest.status == PassStatus.PENDING,
                "Guest allocation context is invalid.",
            )
            spot = self.find(lot.spots, spot_id, "spot_id")
            available = self.guest_spot(
                lot, guest.details.valid_from, guest.details.valid_to
            )
            require(available is spot, "The requested scheduled space is unavailable.")
            guest.spot = spot
            return spot
        require(minutes == 10, "Waitlist offers last ten minutes.")
        spot = self.find(lot.spots, spot_id, "spot_id")
        require(spot in self.free_spots(lot), "Space is unavailable.")
        entry = next((e for e in self.waitlist if e.lot is lot and e.active), None)
        require(entry is not None, "A waiting member is required.")
        permit = self.current_permit(entry.user)
        require(permit and permit.allows(lot), "First member is no longer eligible.")
        entry.remove()
        start = self.now()
        reservation = Reservation(entry, spot, start, start + timedelta(minutes=minutes))
        self.reservations.append(reservation)
        self.notify(
            entry.user,
            f"A space is available at {lot.name}. Confirm within ten minutes.",
        )
        self.publish(lot)
        return reservation

    @synchronized
    def release_specific_space(self, lot, spot_id):
        self.find(lot.spots, spot_id, "spot_id")
        for reservation in self.reservations:
            if (
                reservation.entry.lot is lot
                and reservation.spot.spot_id == spot_id
                and reservation.status
                in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
            ):
                reservation.status = ReservationStatus.CANCELLED
        self.process_waitlist(lot)
        self.publish(lot)

    @synchronized
    def login_sso(self, university_id, password):
        token = self.sso.authenticate(university_id, password)
        existing = next(
            (u for u in self.users if u.university_id == university_id), None
        )
        if existing:
            existing.logged_in = True
            self.current_user = existing
            return existing, False
        candidate = UniversityMember(
            token.university_id,
            token.full_name,
            token.email,
            member_type=token.member_type,
        )
        candidate.password_hash = self.sso.identities[university_id].password_hash
        candidate.system = self
        candidate.logged_in = True
        self.sso_candidate = candidate
        self.current_user = candidate
        return candidate, True

    # Treat the camera reading as evidence for the gate decision. A low-confidence
    # reading goes to manual review instead of automatically admitting the car.
    @synchronized
    def scan_entry(self, actor, gate_id, observation):
        self.authorized(actor, (SecurityGuard, AdministrationSystem))
        gate = self.find(self.gates, gate_id, "gate_id")
        gate.presented_plate = observation.plate_number
        if observation.confidence < 0.8:
            gate.close_barrier()
            return self.decision(
                gate,
                actor,
                observation.plate_number,
                False,
                "Low-confidence ANPR result. Manual review required.",
            )
        return self.enter(actor, gate_id, observation.plate_number)

    def keep_file(self, reference, image=False):
        return store_upload(reference, self.upload_directory, image=image)

