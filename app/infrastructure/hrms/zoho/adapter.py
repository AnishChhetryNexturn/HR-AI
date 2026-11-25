from datetime import date, datetime
from typing import Any
import json 
from decimal import Decimal, InvalidOperation
from calendar import monthrange

from app.core.exceptions import (
    ExternalServiceError,
    ResourceNotFoundError,
    UnsupportedOperationError,
)
from app.domain.models.employee import Employee
from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveBalance,
    LeaveDuration,
    LeaveRequest,
)
from app.domain.models.attendance import AttendanceRecord
from app.domain.ports.hrms_provider import HRMSProvider
from app.infrastructure.hrms.zoho.client import ZohoPeopleClient
from app.domain.models.attendance_location import AttendanceLocation


class ZohoPeopleAdapter(HRMSProvider):
    """
    Zoho People implementation of the HRMSProvider interface.

    Converts Zoho-specific API responses into application
    domain models.
    """

    EMPLOYEE_ENDPOINT = "/api/forms/P_EmployeeView/records"
    LEAVE_BALANCE_ENDPOINT = (
    "/people/api/v2/leavetracker/reports/bookedAndBalance"
    )
    LEAVE_HISTORY_ENDPOINT = "/api/v3/leave-tracker/leaves"
    ATTENDANCE_ENDPOINT = "/api/v3/attendance/entries"
    INDIVIDUAL_ATTENDANCE_ENDPOINT = "/people/api/attendance"
    ATTENDANCE_DATE_FORMAT = "dd/MM/yyyy HH:mm:ss"

    def __init__(self, client: ZohoPeopleClient | None = None):
        self.client = client or ZohoPeopleClient()

    async def get_employee(self, employee_id: str) -> Employee:
        """
        Fetch an employee using their Zoho Employee ID.
        """

        response = await self.client.get(
            self.EMPLOYEE_ENDPOINT,
            params={
                "searchColumn": "EMPLOYEEID",
                "searchValue": employee_id,
            },
        )

        error_record = None

        if isinstance(response, dict):
            error_record = response

        elif (
            isinstance(response, list)
            and len(response) == 1
            and isinstance(response[0], dict)
            and "errorcode" in response[0]
        ):
            error_record = response[0]

        if error_record is not None:
            error_message = error_record.get(
                "message",
                "Unknown Zoho error",
            )
            error_code = error_record.get("errorcode")

            raise ExternalServiceError(
                f"Zoho API error {error_code}: {error_message}"
            )

        # Validate the expected employee response format.
        if not isinstance(response, list):
            raise ExternalServiceError(
                "Zoho returned an unexpected employee response format."
            )

        if not response:
            raise ResourceNotFoundError(
                f"No employee found for employee ID: {employee_id}"
            )

        if len(response) > 1:
            raise ExternalServiceError(
                "Zoho returned multiple employees for one employee ID."
            )

        record = response[0]

        if not isinstance(record, dict):
            raise ExternalServiceError(
                "Zoho returned an invalid employee record."
            )

        returned_employee_id = str(record.get("Employee ID", "")).strip()

        if returned_employee_id != employee_id:
            raise ExternalServiceError(
                "Zoho returned an employee record that does not "
                "match the requested employee ID."
            )

        return Employee(
            employee_id=returned_employee_id,
            first_name=str(record.get("First Name") or "").strip(),
            last_name=str(record.get("Last Name") or "").strip(),
            email=str(record.get("Email address") or "").strip(),
            hrms_record_id=str(record.get("recordId") or "").strip() or None,
            department=record.get("Department") or None,
            designation=record.get("Designation") or None,
            employment_status=record.get("Employee Status") or None,
        )

# --------------------------------------------------------------------------------

    async def get_leave_balances(
        self,
        employee_id: str,
    ) -> list[LeaveBalance]:
        """
        Retrieve leave balances for one employee from Zoho People.
        """

        # Step 1: Retrieve the employee's Zoho internal record ID.
        employee = await self.get_employee(employee_id)

        if not employee.hrms_record_id:
            raise ExternalServiceError(
                "Zoho employee record ID is missing."
            )

        # Step 2: Prepare the current calendar-year report period.
        current_year = date.today().year

        from_date = f"01-Jan-{current_year}"
        to_date = f"31-Dec-{current_year}"

        # Step 3: Request the report for this employee only.
        params = {
            "from": from_date,
            "to": to_date,
            "unit": "Day",
            "employee": json.dumps([employee.hrms_record_id]),
            "startIndex": 0,
            "limit": 1,
        }

        response = await self.client.get(
            self.LEAVE_BALANCE_ENDPOINT,
            params=params,
        )

        # Step 4: Handle Zoho error responses.
        error_record = None

        if isinstance(response, dict) and "errorcode" in response:
            error_record = response

        elif (
            isinstance(response, list)
            and len(response) == 1
            and isinstance(response[0], dict)
            and "errorcode" in response[0]
        ):
            error_record = response[0]

        if error_record is not None:
            raise ExternalServiceError(
                f"Zoho leave API error "
                f"{error_record.get('errorcode')}: "
                f"{error_record.get('message', 'Unknown error')}"
            )

        # Step 5: Validate the report response.
        if not isinstance(response, dict):
            raise ExternalServiceError(
                "Zoho returned an unexpected leave report format."
            )

        report = response.get("report")
        leave_types = response.get("leavetypes")

        if not isinstance(report, dict):
            raise ExternalServiceError(
                "Zoho leave report is missing or invalid."
            )

        if not isinstance(leave_types, dict):
            raise ExternalServiceError(
                "Zoho leave type information is missing or invalid."
            )

        # Step 6: Locate the requested employee's report.
        employee_report = report.get(employee.hrms_record_id)

        if not isinstance(employee_report, dict):
            raise ResourceNotFoundError(
                "No leave report found for the requested employee."
            )

        # Verify the business employee ID as an additional safeguard.
        report_employee = employee_report.get("employee")

        if not isinstance(report_employee, dict):
            raise ExternalServiceError(
                "Employee information is missing from the leave report."
            )

        returned_employee_id = str(
            report_employee.get("id", "")
        ).strip()

        if returned_employee_id != employee_id:
            raise ExternalServiceError(
                "Zoho returned a leave report belonging to a "
                "different employee."
            )

        # Step 7: Convert Zoho leave data into domain models.
        balances: list[LeaveBalance] = []

        for leave_type_id, leave_data in employee_report.items():

            if leave_type_id in ("employee", "totals"):
                continue

            if not isinstance(leave_data, dict):
                continue

            # Some leave types may have booked days but no balance.
            if "balance" not in leave_data:
                continue

            leave_type = leave_types.get(leave_type_id)

            if not isinstance(leave_type, dict):
                raise ExternalServiceError(
                    f"Missing leave type information for ID: "
                    f"{leave_type_id}"
                )

            try:
                available_balance = Decimal(
                    str(leave_data["balance"])
                )
            except (InvalidOperation, TypeError, ValueError):
                raise ExternalServiceError(
                    f"Invalid leave balance returned for "
                    f"leave type: {leave_type_id}"
                )

            balances.append(
                LeaveBalance(
                    leave_type_id=str(leave_type_id),
                    leave_type_name=str(
                        leave_type.get("name") or leave_type_id
                    ),
                    available_balance=available_balance,
                    unit=str(leave_type.get("unit") or "days").lower(),
                )
            )

        return balances

# --------------------------------------------------------------------------------
    
    async def get_leave_history(self, employee_id: str) -> list[LeaveRequest]:
        # First, retrieve the employee to obtain their Zoho record ID.
        employee = await self.get_employee(employee_id)

        if not employee.hrms_record_id:
            raise ExternalServiceError(
                f"No Zoho record ID found for employee: {employee_id}"
            )

        current_year = date.today().year

        params = {
            "from_date": "01-Jan-2020",
            "to_date": f"31-Dec-{current_year}",
            "employee_zoho_ids": json.dumps([employee.hrms_record_id]),
            "approval_status": "ALL",
            "data_select": "ALL",
            "offset": 1,
            "limit": 200,
        }

        response = await self.client.get(
            self.LEAVE_HISTORY_ENDPOINT,
            params=params,
        )

        if not isinstance(response, dict):
            raise ExternalServiceError(
                "Zoho returned an unexpected leave history response."
            )

        if str(response.get("status", "")).lower() not in ("success", "true"):
            raise ExternalServiceError(
                f"Zoho leave history error: {response.get('message', 'Unknown error')}"
            )

        records = response.get("data", [])

        if not isinstance(records, list):
            raise ExternalServiceError(
                "Zoho returned an invalid leave history data format."
            )

        leave_requests = []

        for record in records:
            if not isinstance(record, dict):
                raise ExternalServiceError(
                    "Zoho returned an invalid leave request record."
                )

            # Verify that the record belongs to the requested employee.
            record_employee = record.get("employee") or {}

            if str(record_employee.get("zoho_id", "")) != employee.hrms_record_id:
                raise ExternalServiceError(
                    "Zoho returned a leave request for a different employee."
                )

            leave_type = record.get("leave_type") or {}

            if not isinstance(leave_type, dict):
                raise ExternalServiceError(
                    "Zoho returned an invalid leave type."
                )

            days_data = record.get("days") or {}

            if not isinstance(days_data, dict):
                raise ExternalServiceError(
                    "Zoho returned an invalid leave days structure."
                )

            # Sum the leave_count for each date.
            total_days = Decimal("0")

            try:
                for day_details in days_data.values():
                    if not isinstance(day_details, dict):
                        raise ValueError("Invalid daily leave entry")

                    leave_count = day_details.get("leave_count", "0")
                    total_days += Decimal(str(leave_count))

            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ExternalServiceError(
                    "Zoho returned an invalid leave day count."
                ) from exc

            try:
                from_date = datetime.strptime(
                    record["from_date"], "%d-%b-%Y"
                ).date()

                to_date = datetime.strptime(
                    record["to_date"], "%d-%b-%Y"
                ).date()

            except (KeyError, ValueError, TypeError) as exc:
                raise ExternalServiceError(
                    "Zoho returned invalid leave dates."
                ) from exc

            leave_requests.append(
                LeaveRequest(
                    request_id=str(record.get("leave_id", "")),
                    leave_type_name=str(leave_type.get("name", "Unknown")),
                    from_date=from_date,
                    to_date=to_date,
                    status=str(record.get("approval_status", "UNKNOWN")),
                    number_of_days=total_days,
                )
            )

        return leave_requests

# --------------------------------------------------------------------------------

    
    async def get_attendance(
        self,
        employee_id: str,
        start_date: date,
        end_date: date,
    ) -> list[AttendanceRecord]:

        if start_date > end_date:
            raise ValueError("Start date cannot be after end date.")

        employee = await self.get_employee(employee_id)

        if not employee.hrms_record_id:
            raise ExternalServiceError(
                f"No Zoho record ID found for employee: {employee_id}"
            )

        attendance_records = []

        # Divide the requested date range into monthly API requests.
        current_date = start_date

        while current_date <= end_date:
            last_day = monthrange(
                current_date.year,
                current_date.month,
            )[1]

            month_end = date(
                current_date.year,
                current_date.month,
                last_day,
            )

            chunk_end = min(month_end, end_date)

            params = {
                "employee_zoho_id": employee.hrms_record_id,
                "from_date": current_date.strftime("%d-%b-%Y"),
                "to_date": chunk_end.strftime("%d-%b-%Y"),
            }

            response = await self.client.get(
                self.ATTENDANCE_ENDPOINT,
                params=params,
            )

            if not isinstance(response, dict):
                raise ExternalServiceError(
                    "Zoho returned an unexpected attendance response."
                )

            if str(response.get("status", "")).lower() != "success":
                raise ExternalServiceError(
                    f"Zoho attendance error: "
                    f"{response.get('message', 'Unknown error')}"
                )

            records = response.get("data", [])

            if not isinstance(records, list):
                raise ExternalServiceError(
                    "Zoho returned an invalid attendance data format."
                )

            for record in records:
                if not isinstance(record, dict):
                    raise ExternalServiceError(
                        "Zoho returned an invalid attendance record."
                    )

                record_employee = record.get("employee") or {}

                if str(record_employee.get("zoho_id", "")) != employee.hrms_record_id:
                    raise ExternalServiceError(
                        "Zoho returned an attendance record for a different employee."
                    )

                try:
                    attendance_date = datetime.strptime(
                        record["origin_day"],
                        "%d-%b-%Y",
                    ).date()

                except (KeyError, ValueError, TypeError) as exc:
                    raise ExternalServiceError(
                        "Zoho returned an invalid attendance date."
                    ) from exc

                check_in_data = record.get("punch_in") or {}
                check_out_data = record.get("punch_out") or {}

                try:
                    check_in = (
                        datetime.strptime(
                            check_in_data["punch"],
                            "%d-%b-%Y %I:%M %p",
                        )
                        if check_in_data.get("punch")
                        else None
                    )

                    check_out = (
                        datetime.strptime(
                            check_out_data["punch"],
                            "%d-%b-%Y %I:%M %p",
                        )
                        if check_out_data.get("punch")
                        else None
                    )

                except (ValueError, TypeError) as exc:
                    raise ExternalServiceError(
                        "Zoho returned an invalid attendance punch time."
                    ) from exc

                attendance_records.append(
                    AttendanceRecord(
                        attendance_id=str(record.get("entry_id", "")),
                        attendance_date=attendance_date,
                        check_in=check_in,
                        check_out=check_out,
                        status=None,
                        total_hours=None,
                        lop_days=None,
                    )
                )

            # Move to the first day of the next month.
            if chunk_end == end_date:
                break

            if chunk_end.month == 12:
                current_date = date(chunk_end.year + 1, 1, 1)
            else:
                current_date = date(
                    chunk_end.year,
                    chunk_end.month + 1,
                    1,
                )

        return attendance_records

# --------------------------------------------------------------------------------

    async def create_leave_request(
        self,
        request: CreateLeaveRequest,
    ) -> LeaveRequest:
        """
        Submit a full-day leave request to Zoho People.

        Half-day submission is intentionally blocked until the
        tenant's accepted Zoho session values are verified.
        """

        # 1. Resolve the employee's Zoho internal record ID.
        employee = await self.get_employee(request.employee_id)

        if not employee.hrms_record_id:
            raise ExternalServiceError(
                "Zoho employee record ID is missing."
            )

        # 2. Build the daily leave details.
        days_payload = {}
        total_days = Decimal("0")

        for day in request.days:

            if day.duration == LeaveDuration.HALF_DAY:
                raise UnsupportedOperationError(
                    "Half-day leave submission is not enabled yet. "
                    "Zoho session values must be verified first."
                )

            if day.duration != LeaveDuration.FULL_DAY:
                raise UnsupportedOperationError(
                    f"Unsupported leave duration: {day.duration}"
                )

            # This date representation is provisional. The API
            # documentation does not specify the daily date format.
            zoho_date = day.leave_date.strftime("%d-%b-%Y")

            days_payload[zoho_date] = {
                "leave_count": 1
            }

            total_days += Decimal("1")

        # 3. Prepare the Zoho form payload.
        payload = {
            "employee_zoho_id": employee.hrms_record_id,
            "leave_type_id": request.leave_type_id,
            "from_date": request.from_date.strftime("%d-%b-%Y"),
            "to_date": request.to_date.strftime("%d-%b-%Y"),
            "unit": "Days",
            "days": json.dumps(days_payload),
        }

        if request.reason:
            payload["reason"] = request.reason.strip()

        # 4. Submit the request to Zoho.
        response = await self.client.post(
            self.LEAVE_HISTORY_ENDPOINT,
            data=payload,
        )

        # 5. Validate Zoho's response.
        if not isinstance(response, dict):
            raise ExternalServiceError(
                "Zoho returned an unexpected leave submission response."
            )

        if str(response.get("status", "")).lower() != "success":
            raise ExternalServiceError(
                "Zoho leave submission failed: "
                f"{response.get('message', 'Unknown Zoho error')}"
            )

        response_data = response.get("data")

        if not isinstance(response_data, dict):
            raise ExternalServiceError(
                "Zoho did not return leave request details."
            )

        request_id = response_data.get("id")

        if not request_id:
            raise ExternalServiceError(
                "Zoho did not return the created leave request ID."
            )

        # 6. Map the response into our provider-independent model.
        return LeaveRequest(
            request_id=str(request_id),
            leave_type_name=(
                request.leave_type_name or request.leave_type_id
            ),
            from_date=request.from_date,
            to_date=request.to_date,
            status="SUBMITTED",
            number_of_days=total_days,
        )

# --------------------------------------------------------------------------------

    async def update_employee_profile(
        self,
        employee_id: str,
        updates: dict[str, Any],
    ) -> None:
        raise UnsupportedOperationError(
            "Employee profile updates are not implemented yet."
        )

# --------------------------------------------------------------------------------

    def _build_attendance_params(
    self,
    employee,
    punch_time: datetime,
    punch_type: str,
    location: AttendanceLocation,
    ) -> dict:
        if punch_type not in {"checkIn", "checkOut"}:
            raise ValueError("Invalid attendance punch type.")

        if punch_time.tzinfo is None:
            raise ValueError("Punch timestamp must be timezone-aware.")

        if not employee.employee_id:
            raise ValueError("Employee ID is missing.")

        params = {
            "dateFormat": self.ATTENDANCE_DATE_FORMAT,
            punch_type: punch_time.strftime("%d/%m/%Y %H:%M:%S"),
            "empId": employee.employee_id,
        }

        if location.latitude is not None:
            params["latitude"] = str(location.latitude)

        if location.longitude is not None:
            params["longitude"] = str(location.longitude)

        if location.accuracy is not None:
            params["accuracy"] = str(location.accuracy)

        if location.altitude is not None:
            params["altitude"] = str(location.altitude)

        if location.location:
            params["location"] = location.location.strip()

        return params

    async def check_in(
    self,
    employee_id: str,
    check_in_time: datetime,
    location: AttendanceLocation,
    ) -> dict:
        employee = await self.get_employee(employee_id)

        params = self._build_attendance_params(
            employee=employee,
            punch_time=check_in_time,
            punch_type="checkIn",
            location=location,
        )

        result = await self.client.post(
            self.INDIVIDUAL_ATTENDANCE_ENDPOINT,
            data=params,
        )

        return {
            "action": "check_in",
            "employee_id": employee_id,
            "submitted_at": params["checkIn"],
            "zoho_response": result,
        }

    async def check_out(
    self,
    employee_id: str,
    check_out_time: datetime,
    location: AttendanceLocation,
    ) -> dict:
        employee = await self.get_employee(employee_id)

        params = self._build_attendance_params(
            employee=employee,
            punch_time=check_out_time,
            punch_type="checkOut",
            location=location,
        )

        result = await self.client.post(
            self.INDIVIDUAL_ATTENDANCE_ENDPOINT,
            data=params,
        )

        return {
            "action": "check_out",
            "employee_id": employee_id,
            "submitted_at": params["checkOut"],
            "zoho_response": result,
        }