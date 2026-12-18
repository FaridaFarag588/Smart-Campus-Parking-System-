# The editable rules live in policies.json. This file converts those settings into values used
# by parking decisions and checks them before they affect permit dates, guest approval or
# overdue fines.

"""Validated campus policy defaults for the standalone program."""

from dataclasses import dataclass
import json
from pathlib import Path

from .values import ParkingError, require


# Read business thresholds once so workflows use consistent deadlines.
@dataclass(frozen=True)
class ParkingPolicy:
    semester_boundary_months: tuple = (2, 7, 9)
    fine_due_days: int = 30
    overdue_suspension_days: int = 14
    auto_guest_roles: tuple = ("faculty", "staff")
    auto_guest_require_previous_visit: bool = True
    auto_guest_require_clear_fines: bool = True
    offline_cache_minutes: int = 15

    def __post_init__(self):
        months = self.semester_boundary_months
        require(
            bool(months) and all(type(m) is int and 1 <= m <= 12 for m in months),
            "Semester boundaries must contain month numbers from 1 through 12.",
        )
        require(
            list(months) == sorted(set(months)),
            "Semester boundary months must be sorted and unique.",
        )
        for name, maximum in (
            ("fine_due_days", 365),
            ("overdue_suspension_days", 365),
            ("offline_cache_minutes", 60),
        ):
            value = getattr(self, name)
            require(
                type(value) is int and 1 <= value <= maximum,
                f"{name} must be an integer between 1 and {maximum}.",
            )
        require(
            bool(self.auto_guest_roles)
            and len(set(self.auto_guest_roles)) == len(self.auto_guest_roles)
            and all(
                role in ("student", "faculty", "staff")
                for role in self.auto_guest_roles
            ),
            "Automatic guest roles must be unique university member roles.",
        )
        require(
            type(self.auto_guest_require_previous_visit) is bool
            and type(self.auto_guest_require_clear_fines) is bool,
            "Automatic approval flags must be true or false.",
        )

    @classmethod
    def load(cls, path=None):
        if path is None and not (Path(__file__).resolve().parents[1] / "policies.json").exists():
            return cls()
        path = (
            Path(path)
            if path
            else Path(__file__).resolve().parents[1] / "policies.json"
        )
        try:
            values = json.loads(path.read_text(encoding="utf-8-sig"))
            if "semester_boundary_months" in values:
                values["semester_boundary_months"] = tuple(
                    values["semester_boundary_months"]
                )
            if "auto_guest_roles" in values:
                values["auto_guest_roles"] = tuple(values["auto_guest_roles"])
            return cls(**values)
        except (OSError, ValueError, TypeError, AttributeError) as error:
            raise ParkingError(
                f"Could not load campus policies from {path.name}. {error}"
            ) from error
