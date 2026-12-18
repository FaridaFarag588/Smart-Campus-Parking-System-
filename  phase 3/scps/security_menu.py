# Follow these commands to see what a guard can do at a gate. The menu collects a plate, guest
# credential or override reason. The parking system decides whether entry is allowed and records
# the outcome.

"""Console commands for the security menu."""
from scps import (
    ParkingError,
    PassStatus,
    plate,
)
from scps.console_view import (
    choose,
    yes_no,
    display,
    guest_description,
    prompt,
    local_time,
    select_gate,
    select_lot,
    show,
    read_choice,
)


def security_actions(system, user):
    # Select the physical gate and enter the plate reading. A guest also presents their
    # pass; the model returns the access decision.
    def entry():
        gate = select_gate(system)
        number = prompt("Plate read by the demo camera (e.g. ABC123): ")
        qr = prompt("Guest or permit QR token (paste the token shown on the pass; press Enter for plate entry): ")
        show(gate.validate_entry(user, number, qr))

    # Identify the gate and departing plate so the system can release the occupied space.
    def exit_vehicle():
        gate = select_gate(system)
        show(system.exit(user, gate.gate_id, prompt("Plate of the vehicle leaving (e.g. ABC123): ")))

    # Choose the arriving guest's request. Approval requires the presented identity
    # reference; the decision and reason are recorded.
    def review_guest():
        guest = choose(
            [g for g in system.guest_passes if g.status == PassStatus.PENDING],
            guest_description,
        )
        display("Host contact:", guest.host.full_name, guest.host.email)
        approve = yes_no("Approve this request? Enter y or n (e.g. y): ")
        identity = prompt("ID reference presented by the guest (e.g. DEMO123456): ") if approve else ""
        system.review_guest(
            user, guest.pass_id, approve, prompt("Reason for the guest pass decision (e.g. Guest ID matched): "), identity
        )
        display("  Guest request    " + guest.status.value.upper())

    # Select a denial before overriding it, so the reason for opening the gate can be
    # traced back to the original incident.
    def manual():
        gate = select_gate(system)
        number = prompt("Vehicle plate number (e.g. ABC123): ")
        if read_choice("Manual gate decision, approve or refuse (e.g. refuse): ",
                       ("approve", "refuse")) == "approve":
            denial = choose(
                [
                    e
                    for e in system.access_log.entries
                    if e.event_type == "ENTRY_DENIED"
                    and e.plate_number == plate(number)
                    and e.lot_id == gate.lot.lot_id
                ],
                lambda e: e.timestamp.isoformat() + " | " + e.reason,
            )
            show(
                system.enter(
                    user,
                    gate.gate_id,
                    number,
                    override=(denial.log_id, prompt("Reason for overriding the gate denial (e.g. Permit verified manually): ")),
                )
            )
        else:
            show(system.deny(user, gate.gate_id, number, prompt("Reason for denying entry (e.g. Permit expired): ")))

    # Identify the individual spot whose sensor changed. Its reading affects the lot's
    # reported availability.
    def sensor():
        lot = select_lot(system)
        spot = choose(
            lot.spots, lambda s: f"Bay {s.spot_number} | {'Occupied' if s.is_occupied else 'Free'}",
            title="Choose a parking bay",
        )
        lot.update_occupancy(
            spot.spot_id, yes_no("Does the sensor report an occupied space? Enter y or n (e.g. y): ")
        )
        display("  Sensor reading updated.")

    def correct():
        lot = select_lot(system)
        spot = choose(lot.spots, lambda s: f"Bay {s.spot_number} | {'Occupied' if s.is_occupied else 'Free'}")
        occupied = yes_no("Mark this bay occupied? y / n (e.g. n for a free bay): ")
        reason = prompt("Correction reason (e.g. Confirmed vehicle departure): ")
        system.correct_occupancy(user, lot.lot_id, spot.spot_id, occupied, reason)
        display("  Occupancy corrected and saved in the audit log.")

    def correct_log():
        entry = choose(
            [e for e in system.access_log.entries if e.gate_id
             and e.event_type != "GATE_RECORD_CORRECTED"],
            lambda e: f"{local_time(e.timestamp)} | {e.event_type} | {e.plate_number}",
        )
        system.correct_gate_record(user, entry.log_id, prompt("Correct plate (e.g. ABC123): "),
                                   prompt("Correction reason (e.g. Camera misread the plate): "))
        display("  Gate record corrected and saved in the audit log.")

    # Prepare cached records while connected, disconnect the gate, or reconnect and
    # replay its queued events. Closing the barrier is also available here.
    def offline():
        gate = select_gate(system)
        actions = {"1": "Prepare offline cache", "2": "Disconnect gate",
                   "3": "Reconnect and sync events", "4": "Close barrier"}
        choice = choose(actions, lambda key: actions[key], title="Gate connection")
        if choice == "1":
            gate.prepare_offline_cache(user)
            display("Cache valid until", local_time(gate.cache_expiry))
        elif choice == "2":
            gate.is_online = False
            display("  Gate disconnected. Prepared cache will be used for entry.")
        elif choice == "3":
            gate.is_online = True
            display("Synchronized", gate.sync_offline_events(user), "events.")
        elif choice == "4":
            gate.close_barrier()
            display("  Barrier closed.")
        else:
            raise ParkingError("Select 1, 2, 3 or 4.")

    # Display each recorded event with its time, plate and reason so the guard can
    # reconstruct what happened.
    def logs():
        if not system.access_log.entries:
            display("  No access events recorded yet.")
        for event in system.access_log.entries:
            display("-" * 72)
            display(
                local_time(event.timestamp),
                event.event_type,
                event.plate_number,
                event.reason,
            )

    # Bind the displayed menu order to the commands available to this role.
    return [
        ("Scan plate / guest QR for entry", entry),
        ("Record exit", exit_vehicle),
        ("Review pending guest at arrival", review_guest),
        ("Manual gate review", manual),
        ("Update occupancy sensor", sensor),
        ("Offline cache / reconnect / barrier", offline),
        ("Access log", logs),
        ("Correct occupancy with audit reason", correct),
        ("Correct historical gate plate with audit reason", correct_log),
    ]
