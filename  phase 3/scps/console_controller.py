# This file connects sign-in, the role menus and the saved records. Follow run to see how a
# choice becomes an action, and transaction to see when the change is safe to keep.

"""Coordinate console actions with parking models and persistence."""
import threading
from contextlib import contextmanager
import traceback
from scps import AdministrationSystem, EnforcementOfficer, GuestUser, ParkingError, SecurityGuard, UniversityMember, require
from scps.demo import create_demo
from scps.console_view import local_time, display, password as read_password, prompt, show_status, registration_form, section, show_menu
from scps.member_menu import member_actions, guest_actions
from scps.security_menu import security_actions
from scps.enforcement_menu import enforcement_actions
from scps.admin_menu import admin_actions


def run(data_directory):
    from scps.storage import ProgramStore
    from scps.adapters import QrRenderer

    store = ProgramStore(data_directory / "state.json")
    if store.path.exists():
        # Rebuild the campus and its clock together from the same saved snapshot.
        system, clock = store.load()
    else:
        system, clock = create_demo()
    system.qr_renderer = QrRenderer(data_directory / "qr")
    system.upload_directory = str(data_directory / "uploads")
    # Write the current records as one snapshot. After this succeeds, a later recovery can
    # return to this version.
    system.tick()
    store.save(system, clock)

    def live_update(event):
        if user is None or not user.logged_in or user not in system.users:
            return
        _, lot_id, available = event
        lot = system.find(system.lots, lot_id, "lot_id")
        display(
            f"\n  [LIVE] {lot.name} | {available}/{lot.total_capacity} free spaces",
            flush=True,
        )

    system.subscribe_availability(live_update)
    stop = threading.Event()

    # This lock survives a reload of the model and its own domain lock.
    session_lock = threading.RLock()
    user = None

    # Serialize each mutation with maintenance and restore committed state if it fails.
    # Run one change while other writers wait. Commit by saving the full state. If the
    # operation or the save fails, discard the partial in-memory state and reconnect
    # the session to the last saved version.
    @contextmanager
    def transaction(expected_system):
        nonlocal system, clock, user
        with session_lock:
            require(not stop.is_set(), "Session closed. Reopen the saved project.")
            require(system is expected_system, "Session refreshed. Select the action again.")
            # Remember which member is signed in before running the command. Recovery rebuilds
            # user objects, so the old object cannot be reused.
            previous_id = user.university_id if user else None
            try:
                yield
                # Write the current records as one snapshot. After this succeeds, a later
                # recovery can return to this version.
                store.save(system, clock)
            except BaseException:
                try:
                    # Rebuild the campus and its clock together from the same saved snapshot.
                    system, clock = store.load()
                    system.qr_renderer = QrRenderer(data_directory / "qr")
                    system.upload_directory = str(data_directory / "uploads")
                    system.subscribe_availability(live_update)
                    user = next((u for u in system.users if u.university_id == previous_id), None)
                    # Reconnect the signed-in member to the restored records so their next
                    # command uses the recovered profile.
                    if user:
                        system.current_user = user
                        user.logged_in = True
                except Exception:
                    stop.set()
                    raise
                raise

    # Try to save diagnostic details for the maintainer. The operator receives a short
    # message explaining whether another command can be attempted.
    def report_unexpected():
        try:
            with (data_directory / "errors.log").open("a", encoding="utf-8") as log:
                traceback.print_exc(file=log)
        except OSError:
            pass
        if stop.is_set():
            display("Cannot reload saved data. Closing safely.")
        else:
            display("Unexpected error. You can retry or select another action.")

    # Advance time-based rules while the console waits for input.
    # While the operator is reading a menu, the worker periodically checks timed rules.
    # Its changes use the same save and recovery path as a menu action.
    def maintain():
        while not stop.wait(1):
            try:
                with transaction(system):
                    system.tick()
            except Exception:
                report_unexpected()

    worker = threading.Thread(target=maintain, daemon=True)
    worker.start()
    section("Smart Campus Parking")
    display("  Demo accounts")
    display("  Students       student / student2")
    display("  Faculty/staff  faculty / staff")
    display("  Staff roles    admin / guard / officer")
    display("  Password       Campus-demo-2026")
    display("-" * 72)
    display("  Demo services simulate university, gate, payment and email actions.")
    try:
        while not stop.is_set():
            try:
                if user is None:
                    section("Sign in")
                    display("  Existing user    enter a username, e.g. student")
                    display("  New member       enter university ID 20255078")
                    display("  New visitor      enter guest-register")
                    display("  Close the app    enter quit")
                    name = prompt("\nUniversity ID or demo username (e.g. student, or type quit): ").strip()
                    if name.lower() == "quit":
                        break
                    password = read_password("Account password (demo example: Campus-demo-2026): ")
                    with transaction(system):
                        if name == "guest-register":
                            user = system.register_guest_account(
                                prompt("Guest full name (e.g. Omar Ali): "),
                                prompt("Guest email (e.g. omar@example.com): "), password
                            )
                            display("Your temporary guest login:", user.university_id)
                        elif name in system.sso.identities:
                            user, new_profile = system.login_sso(name, password)
                            # The university recognizes this identity, but the parking program
                            # still needs the member and vehicle details to complete
                            # registration.
                            if new_profile:
                                display("New campus identity. Complete registration.")
                                draft = {}
                                while True:
                                    try:
                                        full_name, vehicle = registration_form(draft)
                                        user.register(full_name, name, vehicle)
                                        break
                                    except (ParkingError, ValueError) as error:
                                        display("Could not register:", error)
                                        display("Correct the form. Press Enter to keep a previous value.")
                                display("Registration Successful")
                        else:
                            user = system.authenticate(name, password)
                menu_system = system
                if isinstance(user, GuestUser) and system.now() >= user.expires_at:
                    display("Temporary guest account expired.")
                    user.logout()
                    user = None
                    continue
                groups = [("Parking", [("Parking availability", lambda: show_status(system))])]
                if isinstance(user, UniversityMember):
                    groups.append(("Member services", member_actions(system, user)))
                if isinstance(user, GuestUser):
                    groups.append(("My visit", guest_actions(system, user)))
                if isinstance(user, (SecurityGuard, AdministrationSystem)):
                    groups.append(("Gate and security", security_actions(system, user)))
                if isinstance(user, (EnforcementOfficer, AdministrationSystem)):
                    groups.append(("Enforcement", enforcement_actions(system, user)))
                if isinstance(user, AdministrationSystem):
                    groups.append(("Administration", admin_actions(system, user, clock)))

                def notices():
                    if not user.notifications:
                        display("  No notifications yet.")
                        return
                    for notice in user.notifications:
                        channel = "EMAIL" if getattr(notice, "to_address", "") else "APP"
                        display(
                            "\n  " + local_time(notice.sent_at), "|", channel,
                        )
                        display("  " + notice.message)
                        for attachment in getattr(notice, "attachments", []):
                            display("  QR image:", attachment)

                def profile():
                    user.update_profile(prompt("Full name (e.g. Sara Ahmed Ali): "), prompt("Email address (e.g. sara@example.com): "))

                groups.append(("My account", [
                    ("Notifications / demo email", notices),
                    ("Edit profile", profile),
                ]))
                actions = [action for _, items in groups for action in items]
                roles = {"UniversityMember": "Member", "GuestUser": "Guest",
                         "SecurityGuard": "Security", "EnforcementOfficer": "Enforcement",
                         "AdministrationSystem": "Administration"}
                role = roles[type(user).__name__]
                show_menu(f"{user.full_name} | {role}", groups)
                value = prompt("Menu action number (e.g. 1, or 0 to sign out): ").strip()
                if value == "0":
                    # Use the same campus records that produced the displayed menu. A failed
                    # operation must be rolled back before a new choice can use them.
                    with transaction(menu_system):
                        user.logout()
                        user = None
                    display("  Signed out successfully.")
                    continue
                require(
                    value.isdigit() and 1 <= int(value) <= len(actions),
                    "Select a listed action.",
                )
                # Maintenance and all console mutations share the same lock.
                # Use the same campus records that produced the displayed menu. A failed
                # operation must be rolled back before a new choice can use them.
                with transaction(menu_system):
                    system.tick()
                    section(actions[int(value) - 1][0])
                    actions[int(value) - 1][1]()
            except (ParkingError, ValueError, OSError) as error:
                display("-" * 72)
                display("Could not complete:", error)
                display("  Please check your input and choose the action again.")
            except Exception:
                report_unexpected()
    except (KeyboardInterrupt, EOFError):
        display("\n  Closing Smart Campus Parking.")
    finally:
        stop.set()
        worker.join()
        display("\n  Smart Campus Parking closed.")


