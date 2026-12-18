# A message belongs to a recipient. The delivery classes add channel-specific details, such as a
# QR attachment for email. The outbox keeps a local record that can be inspected in the
# demonstration.

"""Local notification adapters. Deliveries are recorded in an outbox."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4


@dataclass
class Notification:
    message: str
    notification_id: str = field(default_factory=lambda: str(uuid4()), init=False)
    sent_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc), init=False
    )

    def send(self, recipient):
        recipient.notifications.append(self)
        return True

    @property
    def notificationId(self):
        return self.notification_id

    @property
    def sentAt(self):
        return self.sent_at


@dataclass
class EmailNotification(Notification):
    to_address: str = ""
    qr_code: str = ""
    attachments: list = field(default_factory=list, init=False)

    def attach_qr(self, qr):
        if qr != self.qr_code:
            self.attachments.clear()
        self.qr_code = qr

    def send(self, recipient):
        self.to_address = recipient.email
        system = getattr(recipient, "system", None)
        if system is None and hasattr(recipient, "host"):
            system = recipient.host.system
        if self.qr_code and not self.attachments and system and system.qr_renderer:
            self.attachments.append(system.qr_renderer.render(self.qr_code))
        return super().send(recipient)

    def attachQR(self, qr):
        self.attach_qr(qr)

    @property
    def toAddress(self):
        return self.to_address


@dataclass
class PushNotification(Notification):
    device_token: str = "console"
    platform: str = "console"

    def send(self, recipient):
        return super().send(recipient)

    @property
    def deviceToken(self):
        return self.device_token


# Deliver to the local inbox and attach the QR image when requested.
def deliver_notifications(user, message, email_delivery, qr, clock, qr_renderer, outbox):
    notice = PushNotification(message)
    notice.sent_at = clock()
    notice.send(user)
    if email_delivery:
        delivery = EmailNotification(message)
        delivery.sent_at = clock()
        delivery.attachQR(qr)
        if qr and qr_renderer:
            delivery.attachments.append(qr_renderer.render(qr))
        delivery.send(user)
        outbox.append(delivery)

