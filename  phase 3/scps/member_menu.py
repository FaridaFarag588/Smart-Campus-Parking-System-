# Students and staff use these commands to manage their own vehicles, permits, guests,
# reservations and fines. Each inner function handles one choice. The list at the bottom
# connects the visible menu labels to those functions.

"""Console commands for the member menu."""
from datetime import (
    datetime,
    timedelta,
)
from .campus_rules import CAIRO
from scps import (
    CardDetails,
    GuestDetails,
    PaymentStatus,
    ReservationStatus,
    ZoneType,
)
from scps.console_view import (
    choose,
    yes_no,
    display,
    fine_description,
    guest_description,
    permit_description,
    prompt,
    select_lot,
    show,
    vehicle_form,
    local_time,
    read_license_expiry,
    read_choice,
)


def member_actions(system, user):
    # For the first car, complete the member's registration. For a later car, use the
    # existing profile and add the vehicle there.
    def add_vehicle():
        vehicle = vehicle_form()
        if not user.vehicles:
            user.register(user.full_name, user.university_id, vehicle)
        else:
            user.registerVehicle(vehicle)
        show(vehicle.plateNumber + " registered.")

    # Show the member's own vehicles so the selected plate becomes the one used for
    # parking.
    def switch():
        car = choose(
            user.vehicles, lambda v: f"{v.plate_number} | {'Active' if v.is_active else 'Backup'}",
            title="Choose your active vehicle",
        )
        user.switch_active_vehicle(car.vehicle_id)
        display("  Active vehicle    " + car.plate_number)

    # Ask which car the permit covers and collect the license file. The member receives a
    # review message after the request is accepted.
    def apply():
        car = choose(
            user.vehicles, lambda v: f"{v.plate_number} | {'Active' if v.is_active else 'Backup'}",
            title="Choose the vehicle for this permit",
        )
        if (not car.license_ref or not car.license_expires_at
                or car.license_expires_at <= system.now() or car.license_status == "rejected"):
            path = prompt("License file path, PDF/PNG/JPEG (e.g. C:/Documents/license.pdf): ").strip('"')
            system.submit_license(user, car.vehicle_id, path, system.semester_end())
        permit = user.request_permit(car.vehicle_id, "")
        display("Your request has been received and will be reviewed within 24 hours.")
        display("Application ID:", permit.permit_id)

    # List this member's permits and display the token attached to each one.
    def permits():
        if not user.permits:
            display("  No permits yet. Choose Apply for / renew permit to submit one.")
            return
        for permit in user.permits:
            display("-" * 72)
            display(
                permit_description(permit), "| QR token:", permit.qr_code or "pending"
            )
            display("  Expiry:", local_time(permit.expiry_date), "| Reason:", permit.reason)

    # Collect the host's lot, visit times and guest identity together. These details are
    # needed later when the guard checks the arriving vehicle.
    def request_guest():
        lot, details = visit_form(system)
        guest = user.request_guest_pass(
            details,
            lot.lot_id,
            yes_no("Request trusted-host automatic approval? Enter y or n (e.g. y): "),
        )
        display(guest_description(guest), "| QR token:", guest.qr_code or "pending")

    # Show the member's guest passes so the host can check the review outcome.
    def guests():
        records = [guest for guest in system.guest_passes if guest.host is user]
        if not records:
            display("  No guest passes yet. Choose Request guest pass to submit a visit.")
        for guest in records:
            display("-" * 72)
            display(guest_description(guest), "| QR token:", guest.qr_code or "pending")

    # Select a lot and join its queue. The displayed position tells the member where they
    # stand in line.
    def queue():
        entry = user.join_waitlist(select_lot(system).lot_id)
        display("Queue position:", entry.get_position())

    # Select an existing reservation, then confirm or cancel the offer. Acting on an
    # offer is a separate step from joining the queue.
    def reservations():
        for entry in system.waitlist:
            if entry.user is user and entry.active:
                display(entry.lot.name, "queue position", entry.get_position())
        holds = [
            r
            for r in system.reservations
            if r.entry.user is user
            and r.status in (ReservationStatus.HELD, ReservationStatus.CONFIRMED)
        ]
        if not holds:
            display("  No active reservation offers yet.")
            return
        reservation = choose(
            holds,
            lambda r: (
                f"{r.entry.lot.name} space {r.spot.spot_number} | {r.status.value} | expires {local_time(r.hold_expiry)}"
            ),
        )
        if read_choice("Reservation action, confirm or cancel (e.g. confirm): ",
                       ("confirm", "cancel")) == "confirm":
            reservation.confirm()
        else:
            reservation.cancel()
        display("  Reservation status    " + reservation.status.value.upper())

    # Show the fine identifiers and balances that belong to the signed-in member.
    def fines():
        if not user.view_fines():
            display("  No fines on your account.")
        for fine in user.view_fines():
            display("-" * 72)
            display(fine_description(fine))
            display("  Fine reference    " + fine.fine_id)

    # Select a fine, simulate a gateway result and optionally identify a retry. Show a
    # receipt only after a successful payment.
    def pay():
        fine = choose(user.view_fines(), fine_description)
        display("  Payment amount    " + str(fine.amount) + " EGP")
        token = read_choice("Demo payment result, approve / decline / error (e.g. approve): ",
                            ("approve", "decline", "error"))
        payment = user.pay_fine(
            fine.fine_id,
            CardDetails(token),
            prompt("Payment retry ID (e.g. attempt-001; reuse for a retry, or press Enter for a new attempt): ") or None,
        )
        display("  Payment status    " + payment.status.value.upper())
        if payment.status == PaymentStatus.SUCCESS:
            display(payment.generate_receipt())

    # Keep the member's explanation with the selected fine so an administrator can review
    # that specific charge.
    def appeal():
        fine = choose(user.view_fines(), fine_description)
        system.appeal_fine(user, fine.fine_id, prompt("Reason for appealing the fine (e.g. My permit was active): "))
        display("Appeal submitted.")

    def update_license():
        car = choose(user.vehicles, lambda v: f"{v.plate_number} | license {v.license_status}")
        path = prompt("Replacement license path, PDF/PNG/JPEG (e.g. C:/Documents/license.pdf): ").strip('"')
        system.submit_license(user, car.vehicle_id, path, read_license_expiry())
        display("License document submitted for administration review.")

    # Bind the displayed menu order to the commands available to this role.
    return [
        ("Register vehicle", add_vehicle),
        ("Switch active vehicle", switch),
        ("Apply for / renew permit", apply),
        ("View permits and QR tokens", permits),
        ("Request guest pass", request_guest),
        ("View guest passes", guests),
        ("Join waitlist", queue),
        ("View / confirm / cancel reservations", reservations),
        ("View fines", fines),
        ("Pay fine with demo gateway", pay),
        ("Appeal fine", appeal),
        ("Upload / renew vehicle license", update_license),
    ]


def visit_form(system, account=None):
    lot = choose(
        [l for l in system.lots if l.zone_type == ZoneType.VISITOR],
        lambda l: l.name,
        title="Visitor parking zone",
    )
    example = (system.now().astimezone(CAIRO) + timedelta(days=1)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    display("  Visit times need a date, time and UTC offset. Maximum visit is 24 hours.")
    start = datetime.fromisoformat(prompt(f"Visit start (e.g. {example.isoformat(timespec='minutes')}): "))
    end_example = example + timedelta(hours=4)
    end = datetime.fromisoformat(prompt(f"Visit end (e.g. {end_example.isoformat(timespec='minutes')}): "))
    details = GuestDetails(
        account.full_name if account else prompt("Guest full name (e.g. Omar Ali): "),
        account.email if account else prompt("Guest email address (e.g. omar@example.com): "),
        prompt("Guest plate (e.g. ABC123): "),
        prompt("Fictional guest ID reference (e.g. DEMO123456): "),
        prompt("Purpose of visit (e.g. Campus tour): "),
        start,
        end,
        make=prompt("Guest vehicle brand (e.g. Toyota): "),
        model=prompt("Guest vehicle model (e.g. Corolla): "),
        color=prompt("Guest vehicle color (e.g. Blue): "),
    )
    return lot, details


def guest_actions(system, user):
    def request():
        host_email = prompt("University host email (e.g. student@campus.example): ")
        lot, details = visit_form(system, user)
        guest = system.submit_guest_visit(user, host_email, details, lot.lot_id)
        display(guest_description(guest), "| pending administration/security review")

    def passes():
        records = [g for g in system.guest_passes if getattr(g, "account", None) is user]
        if not records:
            display("  No visits yet. Choose Submit visit request to begin.")
        for guest in records:
            display("-" * 72)
            display(guest_description(guest), "| QR token:", guest.qr_code or "pending")
            for notice in guest.notifications:
                display(notice.message)
                for attachment in getattr(notice, "attachments", []):
                    display("QR image:", attachment)

    return [("Submit visit request", request), ("View my guest passes", passes)]
