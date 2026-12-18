# These classes stand in for equipment and services during a demonstration. They let the same
# parking workflows use a campus identity, a camera reading or a payment response without
# contacting a real university or bank.

"""Replaceable external services used by the runnable diagram programs."""

from dataclasses import dataclass
from pathlib import Path
import hashlib
import hmac
import secrets
from .values import MemberType, ParkingError, require, text, plate


@dataclass
class CampusIdentity:
    university_id: str
    full_name: str
    email: str
    member_type: MemberType
    password_hash: str
    enabled: bool = True


@dataclass(frozen=True)
class IdentityToken:
    university_id: str
    full_name: str
    email: str
    member_type: MemberType


# The demo directory authenticates campus identities independently of parking profiles.
class UniversitySSO:
    """Deterministic university-directory adapter for fictional campus accounts."""

    def __init__(self):
        self.identities = {}

    def add(self, university_id, full_name, email, member_type, password):
        require(university_id not in self.identities, "Campus identity already exists.")
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), 120000
        ).hex()
        identity = CampusIdentity(
            university_id,
            full_name,
            email,
            MemberType(member_type),
            salt + ":" + digest,
        )
        self.identities[university_id] = identity
        return identity

    def authenticate(self, university_id, password=None):
        if password is None:
            require(
                isinstance(university_id, dict),
                "University credentials require ID and password.",
            )
            password = university_id.get("password", "")
            university_id = university_id.get("university_id", "")
        identity = self.identities.get(university_id)
        require(
            identity is not None and identity.enabled,
            "University identity is invalid or disabled.",
        )
        salt, expected = identity.password_hash.split(":")
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), 120000
        ).hex()
        require(
            hmac.compare_digest(actual, expected), "Invalid university credentials."
        )
        return IdentityToken(
            identity.university_id,
            identity.full_name,
            identity.email,
            identity.member_type,
        )


@dataclass(frozen=True)
class PlateObservation:
    plate_number: str
    confidence: float
    image_ref: str = ""


class ANPRCamera:
    """Camera adapter accepts a supplied deterministic observation."""

    def scan(self, number, confidence=1.0, image_ref=""):
        require(0 <= confidence <= 1, "Confidence must be between zero and one.")
        return PlateObservation(plate(number), confidence, image_ref)


class OccupancySensor:
    def observe(self, lot, spot_id, occupied, observed_at=None):
        return lot.update_occupancy(spot_id, occupied, observed_at)


# Demo payment outcomes let tests exercise approval, decline and retry.
class PaymentGateway:
    """Tokenized card/wallet sandbox, never real financial credentials."""

    def charge(self, amount, card):
        from .values import CardDetails

        if isinstance(card, str):
            card = CardDetails(card)
        require(card.method in ("card", "wallet"), "Choose card or wallet.")
        require(
            card.token in ("approve", "decline", "error"),
            "Use a sandbox payment token.",
        )
        require(amount >= 0, "Amount cannot be negative.")
        return card.token == "approve"


class QrRenderer:
    def __init__(self, directory):
        self.directory = str(directory)

    # Write a scannable QR image for the supplied token. The image can then be attached
    # to the demonstration email.
    def render(self, payload):
        import qrcode
        from qrcode.image.svg import SvgPathImage

        digest = hashlib.sha256(payload.encode()).hexdigest()
        target = Path(self.directory) / (digest + ".svg")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            image = qrcode.make(payload, image_factory=SvgPathImage)
            temporary = target.with_suffix(".tmp")
            image.save(str(temporary))
            temporary.replace(target)
        return str(target.resolve())
