# Parking records point to one another: a permit, for instance, points to its vehicle. Saving
# must preserve those links. Loading rebuilds the records before reconnecting them, so two
# references to one car still identify the same car after a restart.

"""Atomic JSON storage with a fixed whitelist of domain classes.

Snapshots preserve object relationships without executing serialized Python code.
Session authentication and transient scanner context are discarded on reload.
"""

from datetime import datetime
from decimal import Decimal
from enum import Enum
import importlib
import json
import os
from pathlib import Path

from .system import ParkingSystem
from .demo import DemoClock
from .values import ParkingError


MODULES = (
    "values",
    "users",
    "permits",
    "parking",
    "violations",
    "notifications",
    "adapters",
)
EXCLUDED = {"system", "clock", "logged_in"}
TRANSIENT = {
    "current_user",
    "observed_lot",
    "presented_identity",
    "verified_guest",
    "guest_allocation",
    "sso_candidate",
    "availability_subscribers",
    "policy",
}


# Build the list of record types the loader knows how to rebuild. Saved class names are
# looked up in this list.
def registry():
    types = {}
    for name in MODULES:
        module = importlib.import_module("scps." + name)
        for value in vars(module).values():
            if isinstance(value, type) and value.__module__ == module.__name__:
                types[value.__name__] = value
    return types


class ProgramStore:
    def __init__(self, path):
        self.path = Path(path)

    def save(self, system, clock):
        with system.lock:
            objects = {}
            seen = {}

            # Track shared objects by identity so references survive a restart.
            # Represent dates and record links in a form JSON can store. Remember
            # objects already seen so several links to one vehicle do not create
            # several vehicles.
            def encode(value):
                if isinstance(value, Enum):
                    return {"enum": type(value).__name__, "value": value.value}
                if value is None or isinstance(value, (str, int, float, bool)):
                    return value
                if isinstance(value, datetime):
                    return {"datetime": value.isoformat()}
                if isinstance(value, Decimal):
                    return {"decimal": str(value)}
                if isinstance(value, (list, tuple, set)):
                    return {
                        "sequence": type(value).__name__,
                        "items": [encode(v) for v in value],
                    }
                if isinstance(value, dict):
                    return {
                        "mapping": [[encode(k), encode(v)] for k, v in value.items()]
                    }
                key = str(id(value))
                if key not in seen:
                    seen[key] = True
                    objects[key] = {"class": type(value).__name__, "fields": {}}
                    objects[key]["fields"] = {
                        k: encode(v)
                        for k, v in vars(value).items()
                        if k not in EXCLUDED
                    }
                return {"ref": key}

            state = {
                k: encode(v)
                for k, v in vars(system).items()
                if k not in TRANSIENT and k not in {"lock", "now"}
            }
            data = {
                "version": 1,
                "offset_seconds": clock.offset.total_seconds(),
                "state": state,
                "objects": objects,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            # Replace the old snapshot only after the complete new file has been written. A
            # failed write before this point leaves the old snapshot in place.
            temporary.replace(self.path)

    def load(self):
        from datetime import timedelta
        from .users import User
        from .permits import Vehicle
        from .parking import ParkingLot, AccessLog

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["version"] != 1:
                raise ValueError("Unsupported snapshot version.")
            types = registry()
            # Allocate the records first. The next pass can then reconnect links even when two
            # records refer to each other.
            objects = {
                key: object.__new__(types[row["class"]])
                for key, row in data["objects"].items()
            }

            # Resolve references against objects allocated during the first pass.
            # Translate a stored value back into its Python form. A stored record
            # reference points to an object allocated during the first loading pass.
            def decode(value):
                if not isinstance(value, dict):
                    return value
                if "enum" in value:
                    return types[value["enum"]](value["value"])
                if "datetime" in value:
                    return datetime.fromisoformat(value["datetime"])
                if "decimal" in value:
                    return Decimal(value["decimal"])
                if "ref" in value:
                    return objects[value["ref"]]
                if "sequence" in value:
                    items = [decode(v) for v in value["items"]]
                    return {"list": list, "tuple": tuple, "set": set}[
                        value["sequence"]
                    ](items)
                if "mapping" in value:
                    return {decode(k): decode(v) for k, v in value["mapping"]}
                raise ValueError("Unknown snapshot value.")

            # Now fill in each record using the objects already allocated. This restores shared
            # vehicles and owners instead of making duplicates.
            for key, row in data["objects"].items():
                for name, value in row["fields"].items():
                    object.__setattr__(objects[key], name, decode(value))
            clock = DemoClock()
            clock.offset = timedelta(seconds=data["offset_seconds"])
            system = ParkingSystem(clock.now)
            for name, value in data["state"].items():
                if name in TRANSIENT or name in {"lock", "now"}:
                    raise ValueError("Invalid persisted field.")
                setattr(system, name, decode(value))
            for value in objects.values():
                if isinstance(value, (User, Vehicle, ParkingLot)):
                    value.system = system
                if isinstance(value, User):
                    value.logged_in = False
                if isinstance(value, AccessLog):
                    value.clock = clock.now
                # Earlier snapshots lack the new licensing fields. Keep these
                # cars blocked until their owner uploads a dated license.
                if isinstance(value, Vehicle):
                    for name, default in (("license_ref", ""), ("license_expires_at", None),
                                          ("license_status", "missing"), ("license_reviewed_by", "")):
                        if not hasattr(value, name):
                            setattr(value, name, default)
                if type(value).__name__ == "GuestPass":
                    for name, default in (("entered_at", None), ("exited_at", None),
                                          ("overstay_fine_id", "")):
                        if not hasattr(value, name):
                            setattr(value, name, default)
                if type(value).__name__ == "Permit" and not hasattr(value, "summer_proof_ref"):
                    value.summer_proof_ref = ""
                # Version-one snapshots created before explicit accessibility auditing.
                if type(value).__name__ == "Permit":
                    if not hasattr(value, "accessible_verified_by"):
                        value.accessible_verified_by = ""
                        value.accessible_verified_at = None

            return system, clock
        except ParkingError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ParkingError(
                "Saved data is invalid. Preserve the file and restore a known valid backup. "
                + str(error)
            ) from error


class InstanceLock:
    """One console writer per data directory, released even after a crash."""

    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        self.stream.seek(0)
        self.stream.write(b"0")
        self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.stream.close()
            raise ParkingError(
                "This data directory is already open in another console."
            ) from error
        return self

    def __exit__(self, *args):
        self.stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self.stream, fcntl.LOCK_UN)
        self.stream.close()
