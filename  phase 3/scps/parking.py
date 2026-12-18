# Read from an individual parking space up to the whole lot. The later classes explain who is
# waiting, how long an offered space is held, and which gate decision was recorded for each
# vehicle.

"""Parking spaces, FIFO reservations, gates and audit records."""

from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4
from .values import ReservationStatus, ZoneType, require, text, plate


@dataclass(eq=False)
class ParkingSpot:
    spot_number: int
    is_accessible: bool = False
    spot_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    occupied_plate: str = field(default="", init=False)
    sensor_occupied: bool = field(default=False, init=False)
    sensor_time: object = field(default=None, init=False)
    lot: object = field(default=None, init=False, repr=False)

    @property
    def is_occupied(self):
        return bool(self.occupied_plate) or self.sensor_occupied

    def occupy_for(self, vehicle_plate):
        require(not self.is_occupied, "Space is occupied.")
        self.occupied_plate = plate(vehicle_plate)

    def free(self):
        self.occupied_plate = ""
        self.sensor_occupied = False

    def occupy(self):
        require(not self.is_occupied, "Space is occupied.")
        self.sensor_occupied = True

    @property
    def spotId(self):
        return self.spot_id

    @property
    def spotNumber(self):
        return self.spot_number

    @property
    def isOccupied(self):
        return self.is_occupied

    @property
    def isAccessible(self):
        return self.is_accessible


# Aggregate individual spots to report lot availability.
@dataclass(eq=False)
class ParkingLot:
    name: str
    zone_type: ZoneType
    total_capacity: int
    lot_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    spots: list = field(default_factory=list, init=False)
    system: object = field(default=None, init=False, repr=False)

    def __post_init__(self):
        self.name = text(self.name, "Lot name")
        require(
            isinstance(self.total_capacity, int) and self.total_capacity > 0,
            "Capacity must be positive.",
        )
        self.spots = [
            ParkingSpot(n, self.zone_type == ZoneType.ACCESSIBLE)
            for n in range(1, self.total_capacity + 1)
        ]
        for spot in self.spots:
            spot.lot = self

    def get_availability(self):
        return len(self.system.free_spots(self))

    @property
    def available_spaces(self):
        return self.get_availability()

    def is_full(self):
        return self.get_availability() == 0

    # Apply a sensor observation to the specific space it describes. The updated count
    # can then be shown to people watching the lot.
    def update_occupancy(self, spot_id, occupied, observed_at=None):
        return self.system.update_occupancy(self.lot_id, spot_id, occupied, observed_at)

    def hold_space(self, member, minutes=10):
        require(minutes == 10, "Waitlist holds last ten minutes.")
        return self.system.offer_space(self, member)

    def release_hold(self, reservation_id, member):
        return self.system.cancel_reservation(member, reservation_id)

    def getAvailability(self):
        return self.get_availability()

    def updateOccupancy(self, spotId, occupied):
        self.update_occupancy(spotId, occupied)

    def isFull(self):
        return self.is_full()

    def holdSpace(self, spotId, minutes):
        self.system.hold_specific_space(self, spotId, minutes)

    def releaseHold(self, spotId):
        self.system.release_specific_space(self, spotId)

    @property
    def lotId(self):
        return self.lot_id

    @property
    def zoneType(self):
        return self.zone_type

    @property
    def totalCapacity(self):
        return self.total_capacity

    @property
    def availableSpaces(self):
        return self.get_availability()


@dataclass(eq=False)
class WaitlistEntry:
    user: object
    lot: ParkingLot
    joined_at: object
    entry_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    active: bool = field(default=True, init=False)

    # Add the request to the queue for the selected lot so its position can be compared
    # with other waiting members.
    def enqueue(self):
        require(self not in self.lot.system.waitlist, "Entry is already queued.")
        self.lot.system.waitlist.append(self)

    def get_position(self):
        active = [e for e in self.lot.system.waitlist if e.lot is self.lot and e.active]
        return active.index(self) + 1 if self in active else 0

    def remove(self):
        self.active = False

    def getPosition(self):
        return self.get_position()

    @property
    def entryId(self):
        return self.entry_id

    @property
    def userId(self):
        return self.user.user_id

    @property
    def joinedAt(self):
        return self.joined_at

    @property
    def position(self):
        return self.get_position()


@dataclass(eq=False)
class Reservation:
    entry: WaitlistEntry
    spot: ParkingSpot
    start_time: object
    hold_expiry: object
    reservation_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    status: ReservationStatus = field(default=ReservationStatus.HELD, init=False)

    def is_expired(self, now):
        if (
            self.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
            and now >= self.hold_expiry
        ):
            self.status = ReservationStatus.EXPIRED
        return self.status == ReservationStatus.EXPIRED

    def confirm(self):
        self.entry.lot.system.confirm_reservation(self.entry.user, self.reservation_id)

    def cancel(self):
        return self.entry.lot.system.cancel_reservation(
            self.entry.user, self.reservation_id
        )

    def isExpired(self, now):
        return self.is_expired(now)

    @property
    def reservationId(self):
        return self.reservation_id

    @property
    def userId(self):
        return self.entry.user.user_id

    @property
    def startTime(self):
        return self.start_time

    @property
    def holdExpiry(self):
        return self.hold_expiry


# Keep the decision history used by enforcement and reporting.
class AccessLog:
    def __init__(self, clock):
        self.entries = []
        self.clock = clock
        self.log_id = ""
        self.timestamp = None
        self.event_type = ""
        self.plate_number = ""
        self.actor_id = ""
        self.reason = ""
        self.lot_id = ""
        self.gate_id = ""

    def record(self, event, plate, actorId):
        self._record(event, plate, actorId)

    # Create a separate history entry with its own identifier and timestamp. Keep the
    # plate, operator, location and reason together for later review.
    def _record(self, event, plate, actorId, reason="", lot_id="", gate_id=""):
        entry = AccessLog(self.clock)
        entry.log_id = str(uuid4())
        entry.timestamp = self.clock()
        entry.event_type = event
        entry.plate_number = plate
        entry.actor_id = actorId
        entry.reason = reason
        entry.lot_id = lot_id
        entry.gate_id = gate_id
        self.entries.append(entry)
        return entry

    # Select log entries inside the requested time window, including its endpoints.
    # Reports use this subset of the gate history.
    def query(self, from_date, to):
        start, end = from_date, to
        require(start <= end, "Report start must precede end.")
        return [e for e in self.entries if start <= e.timestamp <= end]

    @property
    def logId(self):
        return self.log_id

    @property
    def eventType(self):
        return self.event_type

    @property
    def plateNumber(self):
        return self.plate_number

    @property
    def actorId(self):
        return self.actor_id


@dataclass(eq=False)
class Gate:
    lot: ParkingLot
    location: str
    gate_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    is_online: bool = True
    presented_plate: str = field(default="", init=False)
    last_denial_id: str = field(default="", init=False)
    barrier_open: bool = field(default=False, init=False)
    opened_at: object = field(default=None, init=False)
    cache_expiry: object = field(default=None, init=False)
    cached_admitted: set = field(default_factory=set, init=False, repr=False)
    cached_capacity: int = field(default=0, init=False)
    cache_id: str = field(default="", init=False)
    cache_owner_id: str = field(default="", init=False)
    sync_conflicts: list = field(default_factory=list, init=False)
    cached_permits: dict = field(default_factory=dict, init=False, repr=False)
    offline_events: list = field(default_factory=list, init=False, repr=False)

    # Pass the plate and any guest credential to the parking system. The result
    # includes a decision and a reason the guard can explain.
    def validate_entry(self, actor, plate_number, qr_code=""):
        return self.lot.system.enter(actor, self.gate_id, plate_number, qr_code)

    def open_barrier(self):
        self.barrier_open = True
        self.opened_at = self.lot.system.now()

    def close_barrier(self):
        self.barrier_open = False

    def prepare_offline_cache(self, actor):
        return self.lot.system.prepare_offline(self, actor)

    def sync_offline_events(self, actor):
        return self.lot.system.sync_offline(self, actor)

    def validateEntry(self, plate):
        return self.validate_entry(self.lot.system.current_user, plate)

    def openBarrier(self):
        self.open_barrier()

    def syncOfflineEvents(self):
        self.sync_offline_events(self.lot.system.current_user)

    @property
    def gateId(self):
        return self.gate_id

    @property
    def isOnline(self):
        return self.is_online
