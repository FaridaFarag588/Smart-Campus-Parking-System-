# The administration menu collects a decision and its supporting details before passing it to
# the parking system. A menu label at the bottom identifies the function that runs when an
# administrator chooses that number.

"""Console commands for the admin menu."""
from datetime import datetime
from pathlib import Path
from scps import (
    ParkingError,
    PassStatus,
    PermitStatus,
    ViolationType,
    require,
)
from scps.console_view import (
    choose,
    yes_no,
    display,
    fine_description,
    guest_description,
    permit_description,
    prompt,
    local_time,
    read_choice,
)


def admin_actions(system, user, clock):
    # For a pending permit, record an approval or rejection. For an existing permit,
    # offer suspension or cancellation instead.
    def review_permit():
        permit = choose(system.permits, permit_description)
        if permit.status == PermitStatus.PENDING_VERIFICATION:
            display("License file:", permit.vehicle.license_ref)
            display("License expiry:", local_time(permit.vehicle.license_expires_at))
            approve = yes_no("Approve this request? Enter y or n (e.g. y): ")
            system.review_permit(
                user,
                permit.permit_id,
                approve,
                prompt("Reason for your decision (e.g. Evidence reviewed): "),
                approve
                and yes_no("Did you verify accessible parking authorization? Enter y or n (e.g. n): "),
            )
        else:
            choice = read_choice("Permit action, suspend or cancel (e.g. suspend): ",
                                 ("suspend", "cancel"))
            if choice == "suspend":
                permit.suspend(int(prompt("Suspension length in days (e.g. 14): ")))
            elif choice == "cancel":
                permit.cancel()
            system.access_log._record(
                "PERMIT_" + permit.status.value.upper(),
                permit.vehicle.plate_number,
                user.user_id,
            )

    # Choose the guest request under review and record the decision and its reason.
    def guest_review():
        guest = choose(
            [g for g in system.guest_passes if g.status == PassStatus.PENDING],
            guest_description,
        )
        display("Host:", guest.host.full_name, guest.host.email)
        system.review_guest(
            user,
            guest.pass_id,
            yes_no("Approve this request? Enter y or n (e.g. y): "),
            prompt("Reason for your decision (e.g. Evidence reviewed): "),
        )
        display("  Guest request    " + guest.status.value.upper())

    # Select an existing violation rule before changing its published price.
    def fine_amount():
        rule = choose(system.violation_types, lambda t: f"{t.code}: {t.amount}")
        user.set_fine_amount(rule, prompt("New fine amount in EGP (e.g. 150): "))
        display("  Published fine updated.")

    # Define a new kind of violation with its own code, description and price. A repeated
    # code would make citations ambiguous.
    def new_rule():
        rule = ViolationType(
            prompt("New violation code (e.g. BLOCKED_EXIT): "), prompt("Violation name (e.g. Blocked exit): "), prompt("Fine amount in EGP (e.g. 150): ")
        )
        require(
            not any(r.code == rule.code for r in system.violation_types),
            "Code already exists.",
        )
        system.violation_types.append(rule)
        display("  Violation type added    " + rule.code)

    # Choose an appeal and record whether the charge stands, is cancelled or is reduced.
    # A reduction also needs a replacement amount.
    def appeals():
        appeal = choose(
            [a for a in system.appeals if not a.decision],
            lambda a: fine_description(a.fine) + " | " + a.statement,
        )
        decision = read_choice("Appeal decision, reject / cancel / reduce (e.g. reduce): ",
                               ("reject", "cancel", "reduce"))
        amount = prompt("New fine amount after reduction in EGP (e.g. 50): ") if decision == "reduce" else None
        system.review_appeal(
            user, appeal.appeal_id, decision, prompt("Reason for your decision (e.g. Evidence reviewed): "), amount
        )
        display("  Appeal decision saved and the member notified.")

    # Limit the report to the two times entered. Saving a copy is optional and requires a
    # new filename.
    def report():
        start = datetime.fromisoformat(prompt("Report start date and time with UTC offset (e.g. 2026-12-01T00:00+02:00): "))
        end = datetime.fromisoformat(prompt("Report end date and time with UTC offset (e.g. 2026-12-31T23:59+02:00): "))
        result = user.generate_report(start, end)
        display(result)
        output = prompt("New report file path (e.g. parking-report.txt, or press Enter to skip): ").strip('"')
        if output:
            path = Path(output)
            require(not path.exists(), "Choose a new file name.")
            path.write_text(result, encoding="utf-8")
            display("  Report saved to", path.resolve())

    # Move only the demo clock forward, then apply deadlines immediately so the operator
    # can see their effect.
    def advance():
        clock.advance(float(prompt("Minutes to advance the demo clock (e.g. 15): ")))
        system.tick()
        display("Demo time:", local_time(system.now()))

    # Choose the particular registered vehicle that should receive emergency access
    # privileges.
    def emergency():
        vehicle = choose(system.vehicles, lambda v: v.plate_number)
        system.authorize_emergency(user, vehicle.vehicle_id)
        display("  Emergency access authorized    " + vehicle.plate_number)

    def licenses():
        car = choose([v for v in system.vehicles if v.license_status == "pending"],
                     lambda v: f"{v.plate_number} | {v.owner.full_name}")
        display("License document:", car.license_ref)
        display("Valid until:", local_time(car.license_expires_at))
        approve = yes_no("Approve this license? y/n (e.g. y): ")
        system.review_license(user, car.vehicle_id, approve,
                              prompt("Review reason (e.g. Expiry and document verified): "))
        display("  License review    " + car.license_status.upper())

    # Bind the displayed menu order to the commands available to this role.
    return [
        ("Review / suspend / cancel permit", review_permit),
        ("Review guest request", guest_review),
        ("Change published fine amount", fine_amount),
        ("Add violation type", new_rule),
        ("Review appeals", appeals),
        ("Generate dated report", report),
        ("Advance demo clock for expiry tests", advance),
        ("Authorize emergency vehicle", emergency),
        ("Review vehicle license uploads", licenses),
    ]
