"""Vehicle document review and Cairo semester boundaries."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import base64
from io import BytesIO
from .values import require, instant
from .users import UniversityMember, AdministrationSystem

# Embed the Cairo TZif rules so a Windows recipient needs no additional
# installation to display daylight-saving offsets correctly.
try:
    CAIRO = ZoneInfo("Africa/Cairo")
except ZoneInfoNotFoundError:
    CAIRO = ZoneInfo.from_file(BytesIO(base64.b64decode(
        "VFppZjIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQAAAAEAAAAAAAAAVFppZjIAAAAAAAAAAAAAAA"
        "AAAAAAAAAAAAAAAAAAAAAAAACAAAAAAwAAAA3/////fb1Nq//////Ik7Tg/////8j6e9D/////yfzv4P/////Kx+jQ"
        "/////8vLrmD/////zN8p0P/////NrOHg/////87G9ND/////z49m4P/////QqXnQ/////9GEYOD/////0oqtUP////"
        "/oNmNg/////+j0LVD/////6gu5YP/////q1WDQ/////+vs+vD/////7LVtAP/////tz3/w/////+6X8gD/////77Cz"
        "cP/////weSWA//////GR5vD/////8lpZAP/////zcxpw//////Q7jID/////9VWfcP/////2HhGA//////c20vD///"
        "//9/9FAP/////5GAZw//////nhygD/////+vk58P/////7wv2A//////zbvvD//////aWCgP/////+vPJw//////+G"
        "tgAAAAAAAJ4l8AAAAAABZ+mAAAAAAAJ/WXAAAAAAA0kdAAAAAAAEYd5wAAAAAAUrogAAAAAABkMR8AAAAAAHDNWAAA"
        "AAAAgkRXAAAAAACO4JAAAAAAAKBXjwAAAAAArPPIAAAAAAC+f98AAAAAAMscGAAAAAAA3JMXAAAAAADpL1AAAAAAAP"
        "qmTwAAAAABB0KIAAAAAAEYuYcAAAAAASVVwAAAAAABNuHXAAAAAAFDfhAAAAAAAVT1DwAAAAABYZFIAAAAAAF6CT8A"
        "AAAAAX+kgAAAAAABlwo/AAAAAAGdt7gAAAAAAa9DzwAAAAABu+AIAAAAAAHNVwcAAAAAAdnzQAAAAAAB62o/AAAAAA"
        "H4BngAAAAAAgl9dwAAAAACFhmwAAAAAAInpccAAAAAAjRCAAAAAAACRiJ3AAAAAAJSVTgAAAAAAmPMNwAAAAACcGhw"
        "AAAAAAKB328AAAAAAo57qAAAAAACoAe/AAAAAAKso/gAAAAAAr4a9wAAAAACyrcwAAAAAALcLi8AAAAAAujKaAAAAA"
        "AC+gE+AAAAAAMGsM0AAAAAAxf/XgAAAAADJK7tAAAAAAM1/X4AAAAAA0KtDQAAAAADU/ueAAAAAANgqy0AAAAAA3KN"
        "ZgAAAAADfzz1AAAAAAOQi4YAAAAAA507FQAAAAADrommAAAAAAO7OTUAAAAAA8yHxgAAAAAD2TdVAAAAAAPqheYAAA"
        "AAA/c1dQAAAAAECReuAAAAAAQVxz0AAAAABCcVzgAAAAAEM8VdAAAAAARFE+4AAAAABFEv1QAAAAAEYxIOAAAAAARu"
        "BqUAAAAABIEQLgAAAAAEi3EdAAAAAASfDk4AAAAABKjblQAAAAAEvaAWAAAAAATGG90AAAAABMiVjgAAAAAEyk+lAA"
        "AAAAU3U44AAAAABTrInQAAAAAFPavGAAAAAAVCSCUAAAAABkSvBgAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQ"
        "IBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIB"
        "AgECAQIBAgECAQIBAgECAQIBAgECAQIBAgECAQIBAgEAAB1VAAAAACowAQQAABwgAAlMTVQARUVTVABFRVQACkVFVC"
        "0yRUVTVCxNNC41LjUvMCxNMTAuNS40LzI0Cg=="
    )), key="Africa/Cairo")



def license_valid(vehicle, now):
    """Return the status of the optional separate vehicle-document review."""
    return bool(vehicle.license_ref and vehicle.license_status == "approved"
                and vehicle.license_expires_at and now < vehicle.license_expires_at)


def submit_license(system, user, vehicle_id, document, expires_at):
    system.authorized(user, UniversityMember)
    vehicle = system.find(user.vehicles, vehicle_id, "vehicle_id")
    expiry = instant(expires_at)
    require(expiry > system.now(), "License expiry must be in the future.")
    path = system.keep_file(document)
    vehicle.license_ref = path
    vehicle.license_expires_at = expiry
    vehicle.license_status = "pending"
    vehicle.license_reviewed_by = ""
    system.notify(user, "Vehicle license submitted for administration review.")
    return vehicle


def review_license(system, actor, vehicle_id, approve, reason=""):
    system.authorized(actor, AdministrationSystem)
    vehicle = system.find(system.vehicles, vehicle_id, "vehicle_id")
    require(vehicle.license_status == "pending", "Select a pending vehicle license.")
    require(bool(vehicle.license_ref), "No license document was submitted.")
    if approve:
        from .uploads import validate_file
        validate_file(vehicle.license_ref)
        require(vehicle.license_expires_at > system.now(), "The submitted license has expired.")
    vehicle.license_status = "approved" if approve else "rejected"
    vehicle.license_reviewed_by = actor.user_id
    system.access_log._record("LICENSE_" + vehicle.license_status.upper(),
                             vehicle.plate_number, actor.user_id, reason)
    system.notify(vehicle.owner, "Vehicle license " + vehicle.license_status + ". " + reason)
    return vehicle


def approve_vehicle_documents(system, actor, permit):
    # A permit submitted during one term cannot silently become next term's
    # application while waiting for review.
    require(permit.expiry_date is None or system.now() < permit.expiry_date,
            "This application belongs to an earlier term. Submit a new request.")
    vehicle = permit.vehicle
    if vehicle.license_status == "pending":
        system.review_license(actor, vehicle.vehicle_id, True)
    require(license_valid(vehicle, system.now()), "An approved unexpired vehicle license is required.")
