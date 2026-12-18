# An officer can look up a permit or issue a citation. The citation command collects the lot,
# vehicle, published violation type and evidence photo so the resulting fine can be traced to
# its cause.

"""Console commands for the enforcement menu."""
from scps.console_view import (
    choose,
    display,
    prompt,
    select_lot,
)


def enforcement_actions(system, user):
    # Select the lot and violation type, identify the car and supply a photo. The
    # reported citation ID is the reference for later review.
    def citation():
        lot = select_lot(system)
        number = prompt("Vehicle plate number (e.g. ABC123): ")
        rule = choose(system.violation_types, lambda t: f"{t.code}: {t.amount} EGP")
        photo = prompt("Existing evidence photo path, PNG or JPEG (e.g. C:/Photos/violation.jpg): ").strip('"')
        report = system.log_violation(user, number, rule, photo, lot.lot_id)
        display("Citation recorded:", report.violation_id)
        if report.owner is None:
            display("  Vehicle is unregistered. Security has been notified.")
        else:
            display("  Fine recorded and the owner notified.")

    # Select a lot before checking the plate: a permit can allow parking in one zone but
    # exclude another.
    def lookup():
        lot = select_lot(system)
        valid = system.check_permit(prompt("Vehicle plate number (e.g. ABC123): "), lot.lot_id)
        display("  Permit for this zone    " + ("VALID" if valid else "NOT VALID"))

    # Bind the displayed menu order to the commands available to this role.
    return [("Log parking violation", citation), ("Check plate permit", lookup)]
