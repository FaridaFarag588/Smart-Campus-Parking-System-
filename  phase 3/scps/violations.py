# A violation records what happened. A fine records what is owed. A payment records an attempt
# to settle that amount, and an appeal records a request to review it. Keeping these records
# separate preserves the history of a disputed or declined charge.

"""Violations, fines, appeals and deterministic payment processing."""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from .values import FineStatus, PaymentStatus, require, text


def money(value):
    try:
        result = Decimal(str(value))
        require(
            result.is_finite() and result >= 0,
            "Amount must be non-negative and finite.",
        )
        return result.quantize(Decimal(".01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a valid monetary amount.") from None


@dataclass(eq=False)
class ViolationType:
    code: str
    name: str
    amount: Decimal

    def __post_init__(self):
        self.code, self.name = (
            text(self.code, "Code"),
            text(self.name, "Violation name"),
        )
        self.amount = money(self.amount)


@dataclass(eq=False)
class Violation:
    plate_number: str
    type: ViolationType
    photo_ref: str
    timestamp: object
    officer: object
    lot: object
    owner: object = None
    violation_id: str = field(default_factory=lambda: str(uuid4()), init=False)

    # Keep a validated copy of the officer's evidence with the citation so the original
    # incident can be reviewed.
    def attach_photo(self, reference):
        from .uploads import validate_file

        self.photo_ref = self.officer.system.keep_file(reference, image=True)

    def get_owner(self):
        return self.owner

    def attachPhoto(self, ref):
        self.attach_photo(ref)

    def getOwner(self):
        return self.get_owner()

    @property
    def violationId(self):
        return self.violation_id

    @property
    def plateNumber(self):
        return self.plate_number

    @property
    def photoRef(self):
        return self.photo_ref


# Record an individual payment attempt separately from the fine balance.
@dataclass(eq=False)
class Payment:
    fine: object
    amount: Decimal
    request_id: str
    payment_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    transaction_id: str = field(default="", init=False)
    status: PaymentStatus = field(default=PaymentStatus.FAILED, init=False)
    paid_at: object = field(default=None, init=False)

    def process(self, card):
        if self.status == PaymentStatus.SUCCESS:
            return True
        require(
            self.fine.status in (FineStatus.UNPAID, FineStatus.OVERDUE),
            "This fine cannot accept payment.",
        )
        self.amount = money(self.amount)
        require(
            self.amount == self.fine.amount,
            "Payment must match the fine's server-calculated amount.",
        )
        now = self.fine.owner.system.now()
        require(
            card.token in ("approve", "decline", "error"), "Use a demo payment token."
        )
        success = self.fine.owner.system.payment_gateway.charge(self.amount, card)
        self.status = PaymentStatus.SUCCESS if success else PaymentStatus.FAILED
        if self.status == PaymentStatus.SUCCESS:
            self.transaction_id = str(uuid4())
            self.paid_at = now
        return self.status == PaymentStatus.SUCCESS

    # Produce the payment evidence associated with this transaction so the member can
    # refer to it later.
    def generate_receipt(self):
        require(
            self.status == PaymentStatus.SUCCESS, "A failed payment has no receipt."
        )
        return f"Receipt {self.transaction_id} | Fine {self.fine.fine_id} | {self.fine.violation.type.code} | Plate {self.fine.violation.plate_number} | {self.amount} EGP | {self.paid_at.isoformat()}"

    def generateReceipt(self):
        return self.generate_receipt()

    @property
    def paymentId(self):
        return self.payment_id

    @property
    def transactionId(self):
        return self.transaction_id

    @property
    def paidAt(self):
        return self.paid_at


@dataclass(eq=False)
class Fine:
    owner: object
    violation: Violation
    issue_date: object
    fine_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    amount: Decimal = field(init=False)
    status: FineStatus = field(default=FineStatus.RECORDED, init=False)
    state_history: list = field(
        default_factory=lambda: [FineStatus.RECORDED], init=False
    )
    due_at: object = field(init=False)
    overdue_penalty_applied: bool = field(default=False, init=False)
    payments: list = field(default_factory=list, init=False)

    def __post_init__(self):
        self.amount = self.calculate_amount(self.violation.type)
        self.due_at = self.issue_date + timedelta(
            days=self.owner.system.policy.fine_due_days
        )

    # Tell the person responsible for the fine that a charge has been recorded.
    def notify_owner(self):
        require(
            self.status == FineStatus.RECORDED, "The citation notice is already sent."
        )
        self.owner.system.notify(
            self.owner,
            f"Citation {self.violation.type.code}: {self.amount} EGP. Appeal within 14 days.",
            True,
        )
        self.status = FineStatus.UNPAID
        self.state_history.append(FineStatus.UNPAID)

    def calculate_amount(self, violation_type):
        return money(violation_type.amount)

    def mark_paid(self):
        require(
            self.status in (FineStatus.UNPAID, FineStatus.OVERDUE),
            "This fine cannot be paid.",
        )
        require(
            any(
                p.status == PaymentStatus.SUCCESS and p.amount == self.amount
                for p in self.payments
            ),
            "Verified payment is required.",
        )
        self.status = FineStatus.PAID

    def calculateAmount(self, type):
        rule = next(
            (r for r in self.owner.system.violation_types if r.code == type.code), type
        )
        return float(self.calculate_amount(rule))

    def markPaid(self):
        self.mark_paid()

    @property
    def fineId(self):
        return self.fine_id

    @property
    def issueDate(self):
        return self.issue_date


# Keep the review decision associated with the disputed fine.
@dataclass(eq=False)
class Appeal:
    fine: Fine
    statement: str
    submitted_at: object
    appeal_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    decision: str = field(default="", init=False)
    reason: str = field(default="", init=False)


# Standard violation values from the original diagram. Each ParkingSystem owns
# its published rate records, so changing a rate never changes another program.
ViolationType.UNAUTHORIZED_ZONE = ViolationType(
    "UNAUTHORIZED_ZONE", "Parked in an unassigned zone", Decimal("200")
)
ViolationType.NO_PERMIT = ViolationType("NO_PERMIT", "No valid permit", Decimal("200"))
ViolationType.OBSTRUCTION = ViolationType(
    "OBSTRUCTION", "Obstructing a lane", Decimal("350")
)
