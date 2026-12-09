import json
from calendar import monthrange
from datetime import date, datetime
from itertools import product

# from datetime import timedelta
from threading import Lock
from typing import Any

# from typing import Literal
from hr_ai.domain.entities.attendance import (
    AttendanceEntry,
    # AttendanceLocation,
    AttendanceRecord,
)
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    RegularizationRange,
    RegularizationRequest,
)
from hr_ai.domain.errors import ConflictError, IntegrationError, NotFoundError
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient


class ZohoAttendanceRepository:
    """Attendance summaries backed by Zoho People attendance reports."""

    def __init__(
        self,
        client: ZohoPeopleClient,
        present_statuses: set[str],
        unpaid_statuses: set[str],
        scheduled_statuses: set[str],
        regularization_date_format: str = "%d-%b-%Y",
    ) -> None:
        self._client = client
        self._regularization_date_format = regularization_date_format
        self._regularization_lock = Lock()
        self._present_statuses = {status.casefold() for status in present_statuses}
        self._unpaid_statuses = {status.casefold() for status in unpaid_statuses}
        self._scheduled_statuses = {status.casefold() for status in scheduled_statuses}

    def get_summary(self, employee_id: str, start_date: date, end_date: date) -> AttendanceRecord:
        """Summarize Zoho's per-day attendance report over the requested period."""
        report = self._get_attendance_report(employee_id, start_date, end_date)
        if not isinstance(report, dict):
            raise RuntimeError("Zoho attendance report returned an invalid response")
        statuses = [
            str(item.get("Status", "")).casefold()
            for item in report.values()
            if isinstance(item, dict) and "Status" in item
        ]
        if not statuses:
            raise NotFoundError(f"Attendance for {employee_id!r} was not found")
        return AttendanceRecord(
            employee_id=employee_id,
            period_start=start_date,
            period_end=end_date,
            scheduled_days=float(sum(status in self._scheduled_statuses for status in statuses)),
            present_days=float(sum(status in self._present_statuses for status in statuses)),
            unpaid_days=float(sum(status in self._unpaid_statuses for status in statuses)),
        )

    def get_absent_dates(self, employee_id: str, start_date: date, end_date: date) -> list[date]:
        report = self._get_attendance_report(employee_id, start_date, end_date)
        if not isinstance(report, dict):
            raise IntegrationError("Zoho attendance report returned an invalid response.")
        absent = set()
        for key, row in report.items():
            if not isinstance(row, dict):
                continue
            if str(row.get("Status", "")).strip().casefold() != "absent":
                continue
            try:
                day = date.fromisoformat(key)
            except ValueError as exc:
                raise IntegrationError(
                    "Zoho returned an absent entry with an invalid date."
                ) from exc
            if start_date <= day <= end_date:
                absent.add(day)
        return sorted(absent)

    def _get_attendance_report(self, employee_id: str, start_date: date, end_date: date) -> Any:
        result = self._client.get(
            employee_id,
            "/people/api/attendance/getUserReport",
            params={
                "sdate": start_date.isoformat(),
                "edate": end_date.isoformat(),
                "emailId": self._client.token_provider.get_employee_email(employee_id),
                "dateFormat": "yyyy-MM-dd",
            },
        )
        return result.get("attendanceDetails", result)

    def get_entries(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[AttendanceEntry]:
        if start_date > end_date:
            raise ValueError("Start date cannot be after end date.")
        record_id = self._client.token_provider.get_employee_record_id(employee_id)
        entries: list[AttendanceEntry] = []
        current_date = start_date
        while current_date <= end_date:
            chunk_end = min(
                end_date,
                date(
                    current_date.year,
                    current_date.month,
                    monthrange(current_date.year, current_date.month)[1],
                ),
            )
            result = self._client.get(
                employee_id,
                "/api/v3/attendance/entries",
                params={
                    "employee_zoho_id": record_id,
                    "from_date": current_date.strftime("%d-%b-%Y"),
                    "to_date": chunk_end.strftime("%d-%b-%Y"),
                },
            )
            if str(result.get("status", "")).casefold() != "success":
                raise RuntimeError(
                    f"Zoho attendance entries failed: {result.get('message', 'unknown error')}"
                )
            records = result.get("data")
            if not isinstance(records, list):
                raise RuntimeError("Zoho returned an invalid attendance entries response")
            for item in records:
                if not isinstance(item, dict):
                    raise RuntimeError("Zoho returned an invalid attendance entry")
                employee = item.get("employee")
                if not isinstance(employee, dict) or str(employee.get("zoho_id", "")) != record_id:
                    raise RuntimeError("Zoho returned attendance for a different employee")
                try:
                    attendance_date = datetime.strptime(str(item["origin_day"]), "%d-%b-%Y").date()
                    punches = {
                        key: self._parse_punch(item.get(key)) for key in ("punch_in", "punch_out")
                    }
                except (KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError("Zoho returned an invalid attendance entry") from exc
                entries.append(
                    AttendanceEntry(
                        employee_id=employee_id,
                        attendance_date=attendance_date,
                        check_in=punches["punch_in"],
                        check_out=punches["punch_out"],
                    )
                )
            current_date = date.fromordinal(chunk_end.toordinal() + 1)
        return entries

    def submit_regularization(
        self,
        employee_id: str,
        corrections: list[AttendanceCorrection],
        *,
        window: RegularizationRange | None = None,
    ) -> RegularizationRequest:
        expected = {item.worked_date: (item.check_in, item.check_out) for item in corrections}
        if not expected or len(expected) != len(corrections):
            raise ValueError("Select at least one correction and use each date only once.")
        start = window.start_date if window else min(expected)
        end = window.end_date if window else max(expected)
        if any(not start <= day <= end for day in expected):
            raise ValueError("Every correction must be within the selected range.")
        with self._regularization_lock:
            try:
                previous = self._regularization_records(employee_id, start, end)
            except RuntimeError as exc:
                raise IntegrationError("Zoho returned an invalid regularization report.") from exc
            closed = {"approved", "rejected", "cancelled", "canceled"}
            for record in previous.values():
                overlapping = expected.keys() & record.corrections.keys()
                if overlapping and record.status.casefold().strip() not in closed:
                    dates = ", ".join(day.isoformat() for day in sorted(overlapping))
                    raise ConflictError(
                        f"Regularization request {record.request_id} already needs review for "
                        f"{dates}. Zoho status is {record.status}."
                    )
            try:
                self._create_regularization(employee_id, corrections, start, end, window)
            except RuntimeError as exc:
                raise IntegrationError("Zoho rejected the regularization operation.") from exc
            unverified = (
                "Zoho acknowledged the correction, but NexHR could not verify the request. "
                "Check Zoho People before retrying."
            )
            try:
                saved = self._regularization_records(employee_id, start, end)
            except (IntegrationError, RuntimeError) as exc:
                raise ConflictError(unverified) from exc
            matches = [
                record
                for key, record in saved.items()
                if key not in previous and record.corrections == expected
            ]
            if len(matches) != 1:
                raise ConflictError(unverified)
            request = matches[0]
            if request.status.casefold() == "approved":
                self._verify_approved_corrections(employee_id, request)
            return request

    def _verify_approved_corrections(
        self, employee_id: str, request: RegularizationRequest
    ) -> None:
        corrections = request.corrections
        message = (
            f"Zoho approved regularization request {request.request_id}, but NexHR could not "
            "verify that the attendance punches were updated. Check Zoho People before retrying."
        )
        try:
            entries = self.get_entries(employee_id, min(corrections), max(corrections))
        except (IntegrationError, NotFoundError, RuntimeError) as exc:
            raise ConflictError(message) from exc
        matched_dates = set()
        for entry in entries:
            day = entry.attendance_date
            check_in, check_out = entry.check_in, entry.check_out
            if day not in corrections or check_in is None or check_out is None:
                continue
            if check_in.date() != day or check_out.date() != day:
                continue
            actual = (
                check_in.time().replace(second=0, microsecond=0),
                check_out.time().replace(second=0, microsecond=0),
            )
            if actual == corrections[day]:
                matched_dates.add(day)
        if matched_dates != corrections.keys():
            raise ConflictError(message)

    def _create_regularization(
        self,
        employee_id: str,
        corrections: list[AttendanceCorrection],
        start: date,
        end: date,
        window: RegularizationRange | None,
    ) -> None:
        path = "/people/api/attendance/addRegularization"
        # Zoho documents Day, Week and Month for form discovery.
        periods: tuple[str, ...]
        if start == end:
            periods = ("Day", "Month")
        elif window is not None and window.period == "Week":
            periods = ("Week", "Month")
        else:
            periods = ("Month",)
        selected_dates = {item.worked_date for item in corrections}
        details_for_submission: dict[str, object] | None = None
        # Zoho can return a different date range when it does not recognize the input format.
        # Zoho's form example uses month-first numeric dates.
        formats = tuple(dict.fromkeys((self._regularization_date_format, "%Y-%m-%d", "%m-%d-%Y")))
        for date_format, period in product(formats, periods):
            params = {
                "startDate": start.strftime(date_format),
                "endDate": end.strftime(date_format),
            }
            form = self._client.post(
                employee_id,
                path,
                params=params,
                data={"type": "getExistingRecords", "period": period},
            )
            details = form.get("result")
            if str(form.get("status")) != "0" or not isinstance(details, dict):
                raise IntegrationError("Zoho did not return the regularization form.")
            details_for_submission = details
            days = details.get("dayList")
            offered_dates = set()
            if isinstance(days, list):
                for value in days:
                    if not isinstance(value, str):
                        continue
                    for fmt in (date_format, "%Y-%m-%d", "%d-%b-%Y"):
                        try:
                            offered_dates.add(datetime.strptime(value.strip(), fmt).date())
                            break
                        except ValueError:
                            continue
            detail_date_formats = tuple(
                dict.fromkeys((date_format, "%Y-%m-%d", "%d-%b-%Y", "%m-%d-%Y"))
            )
            detail_dates = {
                day
                for day in selected_dates
                if any(
                    isinstance(details.get(day.strftime(fmt)), dict) for fmt in detail_date_formats
                )
            }
            available_dates = offered_dates | detail_dates
            if selected_dates <= available_dates:
                break
        else:
            date_format = self._regularization_date_format
            params = {
                "startDate": start.strftime(date_format),
                "endDate": end.strftime(date_format),
            }
        if details_for_submission is None:
            raise IntegrationError("Zoho did not return the regularization form.")
        if details_for_submission.get("isAttachMentManadatory"):
            raise ValueError("Zoho requires an attachment. Submit this request in Zoho People.")
        if details_for_submission.get("isDescriptionMandatory") and any(
            not item.description for item in corrections
        ):
            raise ValueError("Zoho requires a description for this request.")
        payload = {}
        for item in corrections:
            reason = {"reason": item.reason.value}
            if item.description:
                reason["desc"] = item.description
            payload[item.worked_date.strftime(date_format)] = {
                "ftime": item.check_in.hour * 60 + item.check_in.minute,
                "ttime": item.check_out.hour * 60 + item.check_out.minute,
                "reasonanddesc": reason,
            }
        try:
            response = self._client.post(
                employee_id,
                path,
                params=params,
                data={"type": "addData", "data": json.dumps(payload)},
            )
        except IntegrationError as exc:
            if exc.status_code is not None and exc.status_code < 500:
                raise
            raise ConflictError(
                "The submission outcome is unknown. Check Zoho People before retrying."
            ) from exc
        except RuntimeError as exc:
            raise ConflictError(
                "The submission outcome is unknown. Check Zoho People before retrying."
            ) from exc
        envelope = response.get("response")
        body = envelope if isinstance(envelope, dict) else response
        if str(body.get("status")) != "0" or body.get("errors") or body.get("error"):
            raise ConflictError(
                "Zoho did not confirm the correction. Check Zoho People before retrying."
            )

    def get_regularization_requests(
        self, employee_id: str, start: date, end: date
    ) -> list[RegularizationRequest]:
        try:
            return list(self._regularization_records(employee_id, start, end).values())
        except RuntimeError as exc:
            raise IntegrationError("Zoho returned an invalid regularization report.") from exc

    def get_regularization_request(
        self, employee_id: str, request_id: str
    ) -> RegularizationRequest:
        if not request_id.isascii() or not request_id.isdecimal():
            raise NotFoundError("Regularization request was not found.")
        try:
            records = self._read_regularization_records(employee_id, {"recordId": request_id})
        except RuntimeError as exc:
            raise IntegrationError("Zoho returned an invalid regularization report.") from exc
        if set(records) != {request_id}:
            raise NotFoundError("Regularization request was not found.")
        return records[request_id]

    def get_regularization_status_diagnostics(
        self, employee_id: str, request_id: str
    ) -> dict[str, object]:
        """Return Zoho JSON for a verified employee-owned request before parsing status."""
        if not request_id.isascii() or not request_id.isdecimal():
            raise NotFoundError("Regularization request was not found.")
        owner_id = self._client.token_provider.get_employee_record_id(employee_id)
        payload = self._fetch_regularization_records(employee_id, {"recordId": request_id})
        rows = payload.get("result")
        if (
            not owner_id
            or not isinstance(rows, list)
            or not rows
            or any(
                not isinstance(row, dict)
                or str(row.get("recordId")) != request_id
                or str(row.get("employeeErecno")) != owner_id
                for row in rows
            )
        ):
            raise NotFoundError("Regularization request ownership could not be verified.")
        return payload

    def probe_regularization_approval_details(
        self, employee_id: str, request_id: str, form_id: str, form_link_name: str
    ) -> dict[str, object]:
        """Probe approval details after the caller verifies regularization ownership."""
        stage = "form_lookup"
        try:
            form_link_name = form_link_name.strip()
            if not form_link_name:
                forms = self._client.get(employee_id, "/people/api/forms")
                envelope = forms.get("response")
                rows = envelope.get("result") if isinstance(envelope, dict) else None
                if isinstance(rows, list):
                    for row in rows:
                        if isinstance(row, dict) and str(row.get("componentId")) == form_id:
                            name = row.get("formLinkName")
                            if isinstance(name, str):
                                form_link_name = name.strip()
                            break
                if not form_link_name:
                    return {
                        "stage": stage,
                        "form_id": form_id,
                        "error": "Zoho did not list the regularization form link name.",
                    }
            stage = "approval_details"
            payload = self._client.post(
                employee_id,
                "/people/api/getApprovalDetails",
                data={
                    "formLinkName": form_link_name,
                    "formId": form_id,
                    "recordId": request_id,
                },
                allow_api_error_status=True,
            )
        except IntegrationError as exc:
            return {
                "stage": stage,
                "error": str(exc),
                "zoho_http_status": exc.status_code,
                "zoho_code": exc.provider_code,
            }
        except RuntimeError as exc:
            return {"stage": stage, "error": str(exc)}
        return {"stage": stage, "form_link_name": form_link_name, "zoho_response": payload}

    def _fetch_regularization_records(
        self, employee_id: str, params: dict[str, str]
    ) -> dict[str, object]:
        return self._client.get_allowing_api_error_status(
            employee_id, "/people/api/attendance/getRegularizationRecords", params=params
        )

    def _regularization_records(
        self, employee_id: str, start: date, end: date
    ) -> dict[str, RegularizationRequest]:
        return self._read_regularization_records(
            employee_id,
            {
                "employeeId": employee_id,
                "fromdate": start.isoformat(),
                "todate": end.isoformat(),
                "dateFormat": "yyyy-MM-dd",
            },
        )

    def _read_regularization_records(
        self, employee_id: str, params: dict[str, str]
    ) -> dict[str, RegularizationRequest]:
        record_id = self._client.token_provider.get_employee_record_id(employee_id)
        records: dict[str, RegularizationRequest] = {}
        index = 1
        by_id = "recordId" in params
        while True:
            response = self._fetch_regularization_records(
                employee_id,
                params if by_id else {**params, "startIndex": str(index)},
            )
            rows = response.get("result")
            if str(response.get("status")) != "0" or not isinstance(rows, list):
                raise IntegrationError("Zoho returned an invalid regularization report.")
            for row in rows:
                if not isinstance(row, dict) or str(row.get("employeeErecno")) != record_id:
                    if by_id:
                        raise NotFoundError("Regularization request was not found.")
                    raise IntegrationError("Zoho returned an unexpected employee in the report.")
                try:
                    request_id = str(row["recordId"])
                    status = row["approvalStatus"].strip()
                    corrections = {}
                    for item in row["regDetails"]:
                        try:
                            day = datetime.strptime(
                                item["date"], self._regularization_date_format
                            ).date()
                        except ValueError:
                            day = datetime.strptime(item["date"], "%d-%b-%Y").date()
                        corrections[day] = (
                            datetime.strptime(item["newCheckInTime"], "%I:%M %p").time(),
                            datetime.strptime(item["newCheckOutTime"], "%I:%M %p").time(),
                        )
                    if not request_id.isdecimal() or not status or not corrections:
                        raise ValueError("Missing regularization details.")
                    if request_id in records:
                        raise ValueError("Duplicate regularization record.")
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    raise IntegrationError("Zoho returned invalid regularization details.") from exc
                records[request_id] = RegularizationRequest(
                    request_id=request_id, status=status, corrections=corrections
                )
            if by_id or len(rows) < 200:
                return records
            index += len(rows)

    # def record_punch(
    #     self,
    #     employee_id: str,
    #     punch_type: Literal["check_in", "check_out"],
    #     punch_time: datetime,
    #     location: AttendanceLocation,
    # ) -> AttendanceEntry:
    #     if punch_time.tzinfo is None:
    #         raise ValueError("Attendance punch time must include a timezone.")
    #     today = punch_time.date()
    #     entries = self.get_entries(employee_id, today, today)
    #     open_entries = [entry for entry in entries if entry.check_in and entry.check_out is None]
    #     if punch_type == "check_in" and open_entries:
    #         raise ValueError("An open check-in already exists. Check out before checking in.")
    #     if punch_type == "check_out" and len(open_entries) != 1:
    #         raise ValueError("Exactly one open check-in is required before checking out.")
    #     original_open_entry = open_entries[0] if punch_type == "check_out" else None

    #     punch_field = "checkIn" if punch_type == "check_in" else "checkOut"
    #     data = {
    #         "dateFormat": "dd/MM/yyyy HH:mm:ss",
    #         punch_field: punch_time.strftime("%d/%m/%Y %H:%M:%S"),
    #         "empId": employee_id,
    #         "latitude": str(location.latitude),
    #         "longitude": str(location.longitude),
    #     }
    #     if location.accuracy is not None:
    #         data["accuracy"] = str(location.accuracy)
    #     if location.altitude is not None:
    #         data["altitude"] = str(location.altitude)
    #     self._client.post_allowing_non_object_success(
    #         employee_id,
    #         "/people/api/attendance",
    #         data=data,
    #     )

    #     verified_entries = self.get_entries(employee_id, today, today)
    #     expected = "check_in" if punch_type == "check_in" else "check_out"
    #     verified = next(
    #         (
    #             entry
    #             for entry in verified_entries
    #             if (timestamp := getattr(entry, expected)) is not None
    #             and ZohoAttendanceRepository._within_punch_tolerance(timestamp, punch_time)
    #             and (
    #                 original_open_entry is None
    #                 or (
    #                     entry.attendance_date == original_open_entry.attendance_date
    #                     and entry.check_in is not None
    #                     and original_open_entry.check_in is not None
    #                     and ZohoAttendanceRepository._same_minute(
    #                         entry.check_in,
    #                         original_open_entry.check_in,
    #                     )
    #                 )
    #             )
    #         ),
    #         None,
    #     )
    #     if verified is None:
    #         raise RuntimeError(
    #             f"Zoho accepted the {punch_type.replace('_', '-')} request, "
    #             "but the attendance entry could not be verified. Check Zoho before retrying."
    #         )
    #     return verified

    # @staticmethod
    # def _same_minute(first: datetime, second: datetime) -> bool:
    #     return first.strftime("%Y-%m-%d %H:%M") == second.strftime("%Y-%m-%d %H:%M")

    # @staticmethod
    # def _within_punch_tolerance(saved_time: datetime, punch_time: datetime) -> bool:
    #     saved_minute = saved_time.replace(second=0, microsecond=0, tzinfo=None)
    #     submitted_minute = punch_time.replace(second=0, microsecond=0, tzinfo=None)
    #     return abs(saved_minute - submitted_minute) <= timedelta(minutes=1)

    @staticmethod
    def _parse_punch(value: Any) -> datetime | None:
        if not isinstance(value, dict) or not value.get("punch"):
            return None
        raw = str(value["punch"])
        for date_format in ("%d-%b-%Y %I:%M %p", "%d/%m/%Y %H:%M:%S"):
            try:
                return datetime.strptime(raw, date_format)
            except ValueError:
                continue
        raise ValueError("Invalid Zoho attendance punch timestamp")
