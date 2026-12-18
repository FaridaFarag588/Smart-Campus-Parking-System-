"""Fast, independent units using fixed time, boundary tables and mock collaborators.

These tests apply the lecture's Arrange/Act/Assert and F.I.R.S.T. principles.
The unit group runs without the demo campus, saved records or external services.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from unittest.mock import patch
from contextlib import redirect_stdout
import io
import re

from scps import CardDetails, FineStatus, GuestDetails, GuestPass, PassStatus
from scps import ParkingError, Payment, PaymentStatus, Permit, PermitStatus, PermitType, Vehicle
from scps.notifications import deliver_notifications
from scps.policy import ParkingPolicy
from scps.values import email, instant, plate
from scps.violations import money


NOW = datetime(2027, 3, 1, 12, tzinfo=timezone.utc)


class ConsoleInputUnitTests(unittest.TestCase):
    def test_yes_no_reprompts_after_a_typo(self):
        from scps import console_view as view
        with patch.object(view, "prompt", side_effect=["maybe", "y"]) as prompt, patch.object(view, "display"):
            self.assertTrue(view.yes_no("Approve? y / n (e.g. y)"))
        self.assertEqual(2, prompt.call_count)

    def test_text_choice_reprompts_instead_of_selecting_a_different_action(self):
        from scps import console_view as view
        with patch.object(view, "prompt", side_effect=["typo", "cancel"]), patch.object(view, "display"):
            self.assertEqual("cancel", view.read_choice("Choose confirm or cancel", ("confirm", "cancel")))

    def test_menu_numbers_are_sequential_across_sections(self):
        from scps.console_view import show_menu
        groups = [("Parking", [("View parking", None)]),
                  ("My account", [("View profile", None), ("Notifications", None)])]
        output = io.StringIO()
        with redirect_stdout(output):
            show_menu("Smart Campus Parking", groups)
        numbers = re.findall(r"^\s+(\d+)\. ", output.getvalue(), flags=re.MULTILINE)
        self.assertEqual(["1", "2", "3", "0"], numbers)


class ValidationUnitTests(unittest.TestCase):
    def test_money_valid_equivalence_classes(self):
        for value, expected in [(0, "0.00"), (200, "200.00"), ("15.50", "15.50"),
                                (Decimal("0.01"), "0.01")]:
            with self.subTest(value=value):
                # Arrange/Act: normalize the supplied amount. Assert the exact decimal.
                actual = money(value)
                self.assertEqual(Decimal(expected), actual)

    def test_money_rejects_invalid_equivalence_classes(self):
        for value in [-0.01, "NaN", "Infinity", "-Infinity", "", None, "invalid"]:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    money(value)

    def test_decimal_amounts_avoid_floating_point_accumulation(self):
        actual = money("0.10") + money("0.20")
        self.assertEqual(Decimal("0.30"), actual)

    def test_plate_normalization_equivalence_classes(self):
        for value, expected in [("ab c123", "ABC123"), ("ＡＢＣ１２３", "ABC123"),
                                ("أ ب ج ١٢٣٤", "أبج1234")]:
            with self.subTest(value=value):
                self.assertEqual(expected, plate(value))

    def test_plate_length_boundaries(self):
        for size, accepted in [(1, False), (2, True), (3, True),
                               (23, True), (24, True), (25, False)]:
            with self.subTest(length=size):
                if accepted:
                    self.assertEqual("A" * size, plate("A" * size))
                else:
                    with self.assertRaises(ParkingError):
                        plate("A" * size)

    def test_email_invalid_classes(self):
        for value in ["", "missing-at", "a@b", "a b@example.com", "@example.com"]:
            with self.subTest(value=value):
                with self.assertRaises(ParkingError):
                    email(value)

    def test_aware_time_is_converted_to_utc(self):
        source = datetime(2027, 3, 1, 14, tzinfo=timezone(timedelta(hours=2)))
        self.assertEqual(NOW, instant(source))

    def test_naive_time_is_rejected(self):
        with self.assertRaises(ParkingError):
            instant(datetime(2027, 3, 1, 12))

    def test_policy_integer_boundaries(self):
        for value, accepted in [(0, False), (1, True), (2, True),
                                (59, True), (60, True), (61, False), (True, False)]:
            with self.subTest(minutes=value):
                if accepted:
                    self.assertEqual(value, ParkingPolicy(offline_cache_minutes=value).offline_cache_minutes)
                else:
                    with self.assertRaises(ParkingError):
                        ParkingPolicy(offline_cache_minutes=value)


class PermitUnitTests(unittest.TestCase):
    def setUp(self):
        # BeforeEach equivalent. Every test gets fresh records and a fixed clock.
        self.system = SimpleNamespace(now=Mock(return_value=NOW))
        owner = SimpleNamespace(system=self.system)
        vehicle = Vehicle("ABC123", "Toyota", "Corolla", "White")
        self.permit = Permit(owner, vehicle, "license.pdf", PermitType.STUDENT, NOW)
        self.permit.status = PermitStatus.ISSUED
        self.permit.expiry_date = NOW + timedelta(days=1)

    def test_expiry_boundary_before_at_after(self):
        for delta, expected in [(-1, True), (0, False), (1, False)]:
            with self.subTest(seconds_from_expiry=delta):
                self.permit.status = PermitStatus.ISSUED
                actual = self.permit.is_valid(self.permit.expiry_date + timedelta(seconds=delta))
                self.assertEqual(expected, actual)

    def test_suspension_restores_at_its_exact_deadline(self):
        self.permit.suspend(1)
        self.permit.expiry_date = NOW + timedelta(days=2)
        self.assertFalse(self.permit.is_valid(NOW + timedelta(days=1, seconds=-1)))
        self.assertTrue(self.permit.is_valid(NOW + timedelta(days=1)))

    def test_expiry_takes_precedence_over_suspension_restoration(self):
        self.permit.suspend(1)
        self.assertFalse(self.permit.is_valid(NOW + timedelta(days=1)))
        self.assertEqual(PermitStatus.EXPIRED, self.permit.status)

    def test_invalid_suspension_preserves_status(self):
        with self.assertRaises(ParkingError):
            self.permit.suspend(0)
        self.assertEqual(PermitStatus.ISSUED, self.permit.status)

    def test_qr_generation_is_repeatable_for_an_issued_permit(self):
        token = self.permit.generateQR()
        self.assertTrue(token)
        self.assertEqual(token, self.permit.generateQR())

    def test_cancelled_permit_cannot_generate_a_qr(self):
        self.permit.cancel()
        with self.assertRaises(ParkingError):
            self.permit.generateQR()


class GuestPassUnitTests(unittest.TestCase):
    def setUp(self):
        self.system = SimpleNamespace(now=Mock(return_value=NOW), guest_spot=Mock(return_value=object()))
        host = SimpleNamespace(system=self.system)
        self.details = GuestDetails("Visitor", "visitor@example.com", "VIS123", "",
                                    "Research", NOW + timedelta(hours=1), NOW + timedelta(hours=2))
        self.guest = GuestPass(host, self.details, object(), NOW, "identity-hash")

    def test_approval_preserves_requested_window_and_uses_available_spot(self):
        self.guest.approve()
        self.assertEqual(self.details, self.guest.details)
        self.assertEqual(PassStatus.APPROVED, self.guest.status)
        self.system.guest_spot.assert_called_once_with(self.guest.lot, self.details.valid_from,
                                                     self.details.valid_to)

    def test_guest_time_window_boundaries(self):
        self.guest.approve()
        cases = [(self.details.valid_from - timedelta(seconds=1), False),
                 (self.details.valid_from, True),
                 (self.details.valid_to - timedelta(seconds=1), True),
                 (self.details.valid_to, False)]
        for when, expected in cases:
            with self.subTest(when=when):
                self.assertEqual(expected, self.guest.is_valid(when))

    def test_rejection_has_no_qr_and_keeps_the_reason(self):
        self.guest.reject("Host unavailable")
        self.assertEqual("", self.guest.qr_code)
        self.assertEqual("Host unavailable", self.guest.reason)
        self.assertIsNone(self.guest.spot)

    def test_no_space_leaves_request_pending(self):
        self.system.guest_spot.return_value = None
        with self.assertRaises(ParkingError):
            self.guest.approve()
        self.assertEqual(PassStatus.PENDING, self.guest.status)
        self.assertIsNone(self.guest.spot)


class PaymentUnitTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        system = SimpleNamespace(now=Mock(return_value=NOW), payment_gateway=self.gateway)
        self.fine = SimpleNamespace(amount=Decimal("200.00"), status=FineStatus.UNPAID,
                                    owner=SimpleNamespace(system=system))
        self.payment = Payment(self.fine, self.fine.amount, "attempt-1")

    def test_success_calls_gateway_with_server_amount(self):
        self.gateway.charge.return_value = True
        card = CardDetails("approve")
        self.assertTrue(self.payment.process(card))
        self.gateway.charge.assert_called_once_with(Decimal("200.00"), card)
        self.assertEqual(PaymentStatus.SUCCESS, self.payment.status)
        self.assertEqual(NOW, self.payment.paid_at)

    def test_successful_retry_does_not_charge_twice(self):
        self.gateway.charge.return_value = True
        self.payment.process(CardDetails("approve"))
        transaction = self.payment.transaction_id
        self.assertTrue(self.payment.process(CardDetails("approve")))
        self.gateway.charge.assert_called_once()
        self.assertEqual(transaction, self.payment.transaction_id)

    def test_decline_leaves_fine_untouched_and_has_no_receipt(self):
        self.gateway.charge.return_value = False
        self.assertFalse(self.payment.process(CardDetails("decline")))
        self.assertEqual(FineStatus.UNPAID, self.fine.status)
        self.assertEqual(Decimal("200.00"), self.fine.amount)
        self.assertIsNone(self.payment.paid_at)
        with self.assertRaises(ParkingError):
            self.payment.generate_receipt()

    def test_wrong_amount_never_calls_the_gateway(self):
        self.payment.amount = Decimal("199.99")
        with self.assertRaises(ParkingError):
            self.payment.process(CardDetails("approve"))
        self.gateway.charge.assert_not_called()

    def test_settled_fine_never_calls_the_gateway(self):
        self.fine.status = FineStatus.PAID
        with self.assertRaises(ParkingError):
            self.payment.process(CardDetails("approve"))
        self.gateway.charge.assert_not_called()

    def test_gateway_exception_preserves_unpaid_fine(self):
        self.gateway.charge.side_effect = RuntimeError("Gateway unavailable")
        with self.assertRaisesRegex(RuntimeError, "Gateway unavailable"):
            self.payment.process(CardDetails("approve"))
        self.assertEqual(FineStatus.UNPAID, self.fine.status)
        self.assertEqual(PaymentStatus.FAILED, self.payment.status)


class NotificationUnitTests(unittest.TestCase):
    def test_qr_email_uses_mock_renderer_and_fixed_time(self):
        renderer = Mock()
        renderer.render.return_value = "qr.svg"
        recipient = SimpleNamespace(email="visitor@example.com", notifications=[], system=None)
        outbox = []
        deliver_notifications(recipient, "Approved", True, "token", lambda: NOW, renderer, outbox)
        renderer.render.assert_called_once_with("token")
        self.assertEqual(2, len(recipient.notifications))
        self.assertEqual(1, len(outbox))
        self.assertEqual(["qr.svg"], outbox[0].attachments)
        self.assertEqual(NOW, outbox[0].sent_at)

    def test_push_only_notification_has_no_email_side_effect(self):
        renderer = Mock()
        recipient = SimpleNamespace(notifications=[])
        outbox = []
        deliver_notifications(recipient, "Queue update", False, "", lambda: NOW, renderer, outbox)
        self.assertEqual(1, len(recipient.notifications))
        self.assertEqual([], outbox)
        renderer.render.assert_not_called()
