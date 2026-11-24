from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.exceptions import ExternalServiceError
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.attendance_location import AttendanceLocation
from app.domain.ports.hrms_provider import HRMSProvider


class AttendanceService:
    def __init__(self, hrms_provider: HRMSProvider):
        self.hrms_provider = hrms_provider

        settings = get_settings()
        self.timezone = ZoneInfo(settings.org_timezone)

    # ---------------------------------------------------------
    # Validation helpers
    # ---------------------------------------------------------

    @staticmethod
    def _validate_employee_id(employee_id: str) -> str:
        if not employee_id or not employee_id.strip():
            raise ValueError("Employee ID cannot be empty.")

        return employee_id.strip()

    @staticmethod
    def _validate_date_range(start_date: date, end_date: date) -> None:
        if not isinstance(start_date, date) or not isinstance(end_date, date):
            raise ValueError("Start date and end date must be valid dates.")

        if start_date > end_date:
            raise ValueError("Start date cannot be after end date.")

    @staticmethod
    def _validate_location(location: AttendanceLocation) -> None:
        if not isinstance(location, AttendanceLocation):
            raise ValueError("A valid attendance location is required.")

        if location.latitude is None or location.longitude is None:
            raise ValueError("GPS latitude and longitude are required.")

        if not -90 <= location.latitude <= 90:
            raise ValueError("Invalid GPS latitude.")

        if not -180 <= location.longitude <= 180:
            raise ValueError("Invalid GPS longitude.")

        if location.accuracy is not None and location.accuracy < 0:
            raise ValueError("GPS accuracy cannot be negative.")

    @staticmethod
    def _require_confirmation(confirmed: bool) -> None:
        if confirmed is not True:
            raise ValueError(
                "Explicit employee confirmation is required "
                "before submitting an attendance punch."
            )

    def _get_current_time(self) -> datetime:
        return datetime.now(self.timezone)

    async def _get_today_attendance(
        self,
        employee_id: str,
    ) -> list[AttendanceRecord]:
        today = self._get_current_time().date()

        return await self.hrms_provider.get_attendance(
            employee_id,
            today,
            today,
        )

    @staticmethod
    def _get_open_entries(
        records: list[AttendanceRecord],
    ) -> list[AttendanceRecord]:
        return [
            record
            for record in records
            if record.check_in is not None
            and record.check_out is None
        ]

    @staticmethod
    def _same_minute(
        first: datetime,
        second: datetime,
    ) -> bool:
        """
        Compare timestamps to minute precision.

        Zoho's attendance read API may return timestamps without seconds,
        even when the write API accepted seconds.
        """
        return first.strftime("%Y-%m-%d %H:%M") == (
            second.strftime("%Y-%m-%d %H:%M")
        )

    # ---------------------------------------------------------
    # Read attendance
    # ---------------------------------------------------------

    async def get_attendance(
        self,
        employee_id: str,
        start_date: date,
        end_date: date,
    ) -> list[AttendanceRecord]:

        employee_id = self._validate_employee_id(employee_id)

        self._validate_date_range(start_date, end_date)

        return await self.hrms_provider.get_attendance(
            employee_id,
            start_date,
            end_date,
        )

    # ---------------------------------------------------------
    # Check-in
    # ---------------------------------------------------------

    async def check_in(
        self,
        employee_id: str,
        location: AttendanceLocation,
        *,
        confirmed: bool = False,
    ) -> dict:

        employee_id = self._validate_employee_id(employee_id)
        self._validate_location(location)
        self._require_confirmation(confirmed)

        # Generate the punch time using the organization's timezone.
        punch_time = self._get_current_time()

        # Check the current attendance state before writing.
        today = punch_time.date()

        records = await self.hrms_provider.get_attendance(
            employee_id,
            today,
            today,
        )

        open_entries = self._get_open_entries(records)

        if open_entries:
            raise ValueError(
                "An open check-in already exists. "
                "Please check out before checking in again."
            )

        # Submit the check-in to Zoho.
        result = await self.hrms_provider.check_in(
            employee_id,
            punch_time,
            location,
        )

        # Read attendance again to verify the write.
        updated_records = await self.hrms_provider.get_attendance(
            employee_id,
            today,
            today,
        )

        verified_entry = next(
            (
                record
                for record in self._get_open_entries(updated_records)
                if self._same_minute(record.check_in, punch_time)
            ),
            None,
        )

        if verified_entry is None:
            raise ExternalServiceError(
                "The check-in request was submitted, but the new "
                "open attendance entry could not be verified. "
                "Check Zoho People before trying again."
            )

        return {
            **result,
            "verified": True,
            "attendance_record": verified_entry,
        }

    # ---------------------------------------------------------
    # Check-out
    # ---------------------------------------------------------

    async def check_out(
        self,
        employee_id: str,
        location: AttendanceLocation,
        *,
        confirmed: bool = False,
    ) -> dict:

        employee_id = self._validate_employee_id(employee_id)
        self._validate_location(location)
        self._require_confirmation(confirmed)

        punch_time = self._get_current_time()
        today = punch_time.date()

        # Find the existing open attendance entry.
        records = await self.hrms_provider.get_attendance(
            employee_id,
            today,
            today,
        )

        open_entries = self._get_open_entries(records)

        if not open_entries:
            raise ValueError(
                "No open check-in was found. "
                "Check in before checking out."
            )

        if len(open_entries) > 1:
            raise ValueError(
                "Multiple open attendance entries were found. "
                "Please resolve them in Zoho People before checking out."
            )

        original_entry = open_entries[0]

        # Submit the check-out to Zoho.
        result = await self.hrms_provider.check_out(
            employee_id,
            punch_time,
            location,
        )

        # Read attendance again to verify the write.
        updated_records = await self.hrms_provider.get_attendance(
            employee_id,
            today,
            today,
        )

        # Find the same attendance entry using its date and check-in time.
        matching_entry = next(
            (
                record
                for record in updated_records
                if record.attendance_date == original_entry.attendance_date
                and record.check_in is not None
                and original_entry.check_in is not None
                and self._same_minute(
                    record.check_in,
                    original_entry.check_in,
                )
            ),
            None,
        )

        if matching_entry is None or matching_entry.check_out is None:
            raise ExternalServiceError(
                "The check-out request was submitted, but the completed "
                "attendance entry could not be verified. "
                "Check Zoho People before trying again."
            )

        return {
            **result,
            "verified": True,
            "attendance_record": matching_entry,
        }
