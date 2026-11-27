import json
from typing import Any

from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.errors import IntegrationError, NotFoundError
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient


class ZohoEmployeeRepository:
    """Employee repository backed by the Zoho People Employee form."""

    def __init__(
        self,
        client: ZohoPeopleClient,
        employee_fields: dict[str, str],
        profile_update_fields: dict[str, str],
    ) -> None:
        self._client = client
        self._employee_fields = employee_fields
        self._profile_update_fields = profile_update_fields

    def get_employee(self, employee_id: str) -> Employee:
        """Find and map one employee using their verified Zoho EmployeeID."""
        record_id, record = self._find_record(employee_id=employee_id)
        return self._map_employee(employee_id, record_id, record)

    def _map_employee(self, employee_id: str, record_id: str, record: dict[str, Any]) -> Employee:
        fields = self._employee_fields
        attributes = {
            attribute: value
            for attribute, field_name in fields.items()
            if attribute in {"phone", "address", "emergency_contact"}
            and (value := self._text(record.get(field_name)))
        }
        first_name = self._text(record.get(fields.get("first_name", "FirstName")))
        last_name = self._text(record.get(fields.get("last_name", "LastName")))
        email = self._text(record.get(fields.get("email", "EmailID")))
        resolved_id = self._text(record.get(fields.get("employee_id", "EmployeeID")))
        if not resolved_id or not email:
            raise RuntimeError("Zoho employee record is missing its ID or email")
        name = " ".join(part for part in (first_name, last_name) if part).strip()
        return Employee(
            employee_id=resolved_id,
            name=name or email,
            email=email,
            department=self._text(record.get(fields.get("department", "Department"))),
            job_title=self._text(record.get(fields.get("job_title", "Designation"))),
            manager_id=self._text(record.get(fields.get("manager_id", "Reporting_To"))),
            attributes=attributes,
        )

    def update_profile(self, employee_id: str, changes: dict[str, str]) -> Employee:
        """Update profile fields only after application validation and confirmation."""
        unsupported = set(changes) - self._profile_update_fields.keys()
        if unsupported:
            raise ValueError(f"No Zoho field mapping configured for {sorted(unsupported)}")
        record_id, _record = self._find_record(employee_id=employee_id)
        input_data = {self._profile_update_fields[field]: value for field, value in changes.items()}
        result = self._client.post(
            employee_id,
            "/api/forms/json/employee/updateRecord",
            data={"recordId": record_id, "inputData": json.dumps(input_data)},
        )
        self._ensure_success(result)
        verified_record_id, verified_record = self._find_record(employee_id=employee_id)
        if verified_record_id != record_id:
            raise RuntimeError("Zoho returned a different employee after the profile update")
        mismatches = [
            field
            for field, value in changes.items()
            if self._text(verified_record.get(self._profile_update_fields[field])) != value.strip()
        ]
        if mismatches:
            raise IntegrationError(
                "Zoho acknowledged the profile update, but saved values could not be verified "
                f"for: {', '.join(sorted(mismatches))}. Check Zoho before retrying."
            )
        return self._map_employee(employee_id, verified_record_id, verified_record)

    def _find_record(self, employee_id: str) -> tuple[str, dict[str, Any]]:
        result = self._client.get(
            employee_id,
            "/api/forms/employee/getRecords",
            params={
                "searchParams": json.dumps(
                    {
                        "searchField": self._employee_fields.get("employee_id", "EmployeeID"),
                        "searchOperator": "Is",
                        "searchText": employee_id,
                    }
                )
            },
        )
        response = result.get("response")
        records = response.get("result") if isinstance(response, dict) else None
        if not isinstance(records, list):
            raise RuntimeError("Zoho employee lookup returned an invalid response")
        for item in records:
            if not isinstance(item, dict):
                continue
            for record_id, values in item.items():
                candidates = values if isinstance(values, list) else [values]
                for record in candidates:
                    if (
                        isinstance(record, dict)
                        and self._text(
                            record.get(self._employee_fields.get("employee_id", "EmployeeID"))
                        )
                        == employee_id
                    ):
                        return str(record.get("Zoho_ID", record_id)), record
        raise NotFoundError(f"Employee {employee_id!r} was not found in Zoho People")

    @staticmethod
    def _ensure_success(payload: dict[str, Any]) -> None:
        response = payload.get("response")
        if not isinstance(response, dict) or response.get("status") not in (0, "0"):
            raise RuntimeError("Zoho People rejected the employee profile update")

    @staticmethod
    def _text(value: object) -> str:
        if isinstance(value, dict):
            value = value.get("value", value.get("name", value.get("displayValue", "")))
        return str(value).strip() if value is not None else ""
