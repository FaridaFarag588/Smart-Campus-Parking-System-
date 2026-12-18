# These helpers handle conversations with the operator. They display numbered choices, read
# answers and turn the selected number back into the corresponding parking record.

"""Console forms and presentation for SCPS."""
from getpass import getpass
import sys
import textwrap
from scps import AccessDecision, ParkingError, ReservationStatus, Vehicle, require

def password(message):
    print(textwrap.fill(message.strip().rstrip(":"), width=72, initial_indent="  ", subsequent_indent="  "))
    return getpass("  > ") if sys.stdin.isatty() else input("  > ")

def prompt(message):
    print(textwrap.fill(message.strip().rstrip(":"), width=72, initial_indent="  ", subsequent_indent="  "))
    return input("  > ")

def display(*values, **options):
    separator = options.pop("sep", " ")
    if separator is None:
        separator = " "
    content = separator.join(str(value) for value in values)
    lines = []
    for line in content.split("\n"):
        lines.append(textwrap.fill(line, width=72, subsequent_indent="  ",
                                   break_long_words=False, break_on_hyphens=False))
    print("\n".join(lines), **options)


def section(title):
    print("\n" + "=" * 72)
    print("  " + title.upper())
    print("=" * 72)


def show_menu(title, groups):
    section(title)
    number = 1
    for name, actions in groups:
        print("\n  " + name.upper())
        print("-" * 72)
        for label, _ in actions:
            print(f"  {number:2d}. {label}")
            number += 1
    print("-" * 72)
    print("   0. Sign out")
    print("  Example    enter 1 to view parking, or 0 to sign out.")


def read_choice(message, values):
    while True:
        answer = prompt(message).strip().lower()
        if answer in values:
            return answer
        display("  Allowed values    " + " / ".join(values))
        display("  Example           " + values[0])


def yes_no(message):
    return read_choice(message, ("y", "n")) == "y"

# Translate the numbered menu choice back into its underlying record.
# Display a numbered list, then translate the typed number into the actual record. Zero
# lets the operator back out before making a change.
def choose(records, description, title="Select an item"):
    records = list(records)
    require(records, "No records are available.")
    print("\n  " + title.upper())
    print("-" * 72)
    for index, record in enumerate(records, 1):
        prefix = f"  {index:2d}. "
        print(textwrap.fill(description(record), width=72, initial_indent=prefix,
                            subsequent_indent=" " * len(prefix)))
    print("   0. Cancel and return to the menu")
    print("-" * 72)
    value = prompt(f"Select a number from 1 to {len(records)}, or 0 to cancel (e.g. 1): ").strip()
    if value == "0":
        raise ParkingError("Cancelled.")
    require(
        value.isdigit() and 1 <= int(value) <= len(records), "Select a listed number."
    )
    return records[int(value) - 1]


def show(value):
    print("-" * 72)
    if isinstance(value, AccessDecision):
        display(("GRANTED: " if value.granted else "DENIED: ") + value.reason)
    else:
        display(value)
    print("-" * 72)


def select_lot(system):
    return choose(
        system.lots,
        lambda x: (
            f"{x.name} | {x.zone_type.value} | {x.get_availability()}/{x.total_capacity} free"
        ),
        title="Parking zones",
    )


def select_gate(system):
    return choose(
        system.gates,
        lambda x: f"{x.location} | {'online' if x.is_online else 'offline'}",
        title="Parking gates",
    )


def vehicle_form():
    return Vehicle(
        prompt("Plate (e.g. ABC123): "),
        prompt("Vehicle brand (e.g. Toyota): "),
        prompt("Model (e.g. Corolla): "),
        prompt("Color (e.g. White): "),
    )


def registration_form(draft):
    """Keep submitted fields available when the registration form is corrected."""
    fields = (
        ("full_name", "Full name", "Sara Ahmed Ali"),
        ("plate", "Plate", "ABC123"),
        ("make", "Vehicle brand", "Toyota"),
        ("model", "Model", "Corolla"),
        ("color", "Color", "White"),
    )
    for key, label, example in fields:
        previous = draft.get(key, "")
        hint = f" [Enter keeps {previous}]" if previous else f" (e.g. {example})"
        entered = prompt(label + hint)
        draft[key] = entered or previous
    require(bool(draft["full_name"].strip()), "Full name is required.")
    return draft["full_name"], Vehicle(
        draft["plate"], draft["make"], draft["model"], draft["color"]
    )


def permit_description(p):
    status = p.get_status().name.replace("_", " ").title()
    category = p.type.value.replace("_", " ").title()
    return f"{p.owner.full_name} | {p.vehicle.plate_number} | {status} | {category}"


def guest_description(g):
    window = f"{local_time(g.details.valid_from)} to {local_time(g.details.valid_to)}"
    return f"{g.details.name} | {g.details.plate} | {g.status.value.upper()} | {window}"


def fine_description(f):
    return f"{f.owner.full_name} | {f.violation.plate_number} | {f.amount:.2f} EGP | {f.status.value.upper()}"


# Reservations and guest allocations can make an empty space unavailable.
# For each lot, show whether each space is occupied, reserved or available. A
# reservation matters even if no vehicle has arrived yet.
def show_status(system):
    for lot in system.lots:
        print(f"\n  {lot.name.upper()} | {lot.zone_type.value.replace('_', ' ').title()}")
        print("-" * 72)
        if lot.zone_type.value == "accessible":
            print("Accessible parking requires verified administration authorization.")
        else:
            print("Use the zone authorized by your permit. Spaces are allocated by availability.")
        for spot in lot.spots:
            holds = [
                r
                for r in system.reservations
                if r.spot is spot
                and r.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
                and system.now() < r.hold_expiry
            ]
            guest = any(
                g.spot is spot and g.is_valid(system.now()) for g in system.guest_passes
            )
            state = (
                "occupied"
                if spot.is_occupied
                else "reserved"
                if holds or guest
                else "available"
            )
            print(f"  Bay {spot.spot_number:<3} {state.upper():<10} {spot.occupied_plate or '-'}")
        available = lot.get_availability()
        label = "FULL" if available == 0 else "AVAILABLE"
        print(f"  Free spaces    {available}/{lot.total_capacity} | {label}")
        print("-" * 72)



def local_time(value):
    """Show Cairo time with its current UTC offset, including summer time."""
    from .campus_rules import CAIRO
    return value.astimezone(CAIRO).strftime("%Y-%m-%d %H:%M %Z") if value else "not issued"


def read_license_expiry():
    """A printed license date remains valid through the end of that Cairo day."""
    from datetime import date, datetime, time, timedelta
    from .campus_rules import CAIRO
    example = (datetime.now(CAIRO).date() + timedelta(days=365)).isoformat()
    day = date.fromisoformat(prompt(f"License expiry date, YYYY-MM-DD (e.g. {example}): "))
    return datetime.combine(day + timedelta(days=1), time.min, tzinfo=CAIRO)
