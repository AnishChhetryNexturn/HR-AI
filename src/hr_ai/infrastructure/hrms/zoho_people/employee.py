import json
import re
from typing import Any

from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.errors import (
    IntegrationError,
    NotFoundError,
    ProfileVerificationError,
    RequestRejectedError,
    ValidationError,
)
from hr_ai.domain.services.profile_address import (
    ADDRESS_COMPONENTS,
    ADDRESS_FIELDS,
    parse_profile_address,
)
from hr_ai.domain.services.reporting_leads import REPORTING_LEAD_FIELDS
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

    def _field_components(self, employee_id: str) -> list[dict[str, Any]]:
        metadata = self._client.get(employee_id, "/api/forms/employee/components")
        response = metadata.get("response")
        components = response.get("result") if isinstance(response, dict) else None
        if not isinstance(components, list):
            raise IntegrationError("Zoho People did not return Employee form field metadata")
        return [component for component in components if isinstance(component, dict)]

    def get_reporting_lead_options(self, employee_id: str, field: str) -> dict[str, str]:
        label = self._profile_update_fields.get(field)
        if field not in REPORTING_LEAD_FIELDS or not label:
            raise ValueError("No reporting lookup is configured for this field")
        for component in self._field_components(employee_id):
            if component.get("labelname") != label:
                continue
            options = component.get("Options")
            if component.get("comptype") == "Lookup" and isinstance(options, dict):
                return {
                    option["Id"]: option["Value"]
                    for option in options.values()
                    if isinstance(option, dict)
                    and isinstance(option.get("Id"), str)
                    and re.fullmatch(r"[0-9]+", option["Id"])
                    and isinstance(option.get("Value"), str)
                    and option["Value"].strip()
                }
        raise IntegrationError("Zoho People did not return choices for this reporting lookup")

    def _map_employee(self, employee_id: str, record_id: str, record: dict[str, Any]) -> Employee:
        fields = self._employee_fields
        attributes = {
            attribute: value
            for attribute, field_name in fields.items()
            if attribute
            in {
                "phone",
                "address",
                "emergency_contact",
                "nickname",
                "work_phone",
                "present_address",
                "personal_email",
                "nearest_airport_city",
            }
            and (
                value := self._profile_value(
                    attribute,
                    record.get(f"{field_name}.childValues", record.get(field_name))
                    if attribute in ADDRESS_FIELDS
                    else record.get(field_name),
                )
            )
        }
        attributes.update(
            {
                field: value
                for field in REPORTING_LEAD_FIELDS
                if (label := self._profile_update_fields.get(field))
                and (value := self._text(record.get(label)))
                and value != self._text(record.get(f"{label}.ID"))
            }
        )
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
        record_id, record = self._find_record(employee_id=employee_id)
        reporting_changes = changes.keys() & REPORTING_LEAD_FIELDS
        if reporting_changes:
            lead_ids = [
                changes.get(field)
                or self._text(record.get(f"{self._profile_update_fields.get(field)}.ID"))
                for field in REPORTING_LEAD_FIELDS
            ]
            if lead_ids[0] and lead_ids[0] == lead_ids[1]:
                raise ValidationError("Reporting Lead and Project Lead cannot be the same person")
        for field in reporting_changes:
            if changes[field] not in self.get_reporting_lead_options(employee_id, field):
                raise ValidationError("This reporting lead is no longer available in Zoho People")
        input_data = {
            self._profile_update_fields[field]: (
                parse_profile_address(value) if field in ADDRESS_FIELDS else value
            )
            for field, value in changes.items()
        }
        result = self._client.post(
            employee_id,
            "/api/forms/json/employee/updateRecord",
            data={"recordId": record_id, "inputData": json.dumps(input_data)},
        )
        self._ensure_success(result)
        try:
            verified_record_id, verified_record = self._find_record(employee_id=employee_id)
        except (IntegrationError, NotFoundError, RuntimeError) as exc:
            raise ProfileVerificationError(
                "Zoho acknowledged the profile update, but the record could not be verified."
            ) from exc
        if verified_record_id != record_id:
            raise ProfileVerificationError(
                "Zoho returned a different employee after the profile update"
            )
        read_labels = {
            field: self._employee_fields.get(field, self._profile_update_fields[field])
            for field in changes
        }
        verified_record = self._resolve_read_back_labels(employee_id, verified_record, read_labels)
        mismatches = [
            field
            for field, value in changes.items()
            if not self._matches_saved_value(
                field, self._read_back_value(field, verified_record, read_labels[field]), value
            )
        ]
        if mismatches:
            raise ProfileVerificationError(
                "Zoho acknowledged the profile update, but saved values could not be verified "
                f"for: {', '.join(sorted(mismatches))}. Check Zoho before retrying."
            )
        return self._map_employee(employee_id, verified_record_id, verified_record)

    def _resolve_read_back_labels(
        self, employee_id: str, record: dict[str, Any], read_labels: dict[str, str]
    ) -> dict[str, Any]:
        resolved = record.copy()
        missing = {}
        for field, label in read_labels.items():
            if label not in record and (
                field not in REPORTING_LEAD_FIELDS or f"{label}.ID" not in record
            ):
                write_label = self._profile_update_fields.get(field, label)
                if write_label in record:
                    resolved[label] = record[write_label]
                else:
                    missing[field] = label
        if not missing:
            return resolved
        try:
            components = self._field_components(employee_id)
        except (IntegrationError, RuntimeError):
            return resolved
        for field, read_label in missing.items():
            write_label = self._profile_update_fields.get(field, read_label)
            display_labels = [
                component["displayname"]
                for component in components
                if isinstance(component, dict)
                and component.get("labelname") == write_label
                and isinstance(component.get("displayname"), str)
                and component["displayname"] in record
            ]
            if len(display_labels) == 1:
                resolved[read_label] = record[display_labels[0]]
        return resolved

    def _read_back_value(self, field: str, record: dict[str, Any], label: str) -> object:
        if field in REPORTING_LEAD_FIELDS:
            return record.get(f"{label}.ID")
        if field in ADDRESS_FIELDS:
            for candidate in (label, self._profile_update_fields.get(field, label)):
                child_key = f"{candidate}.childValues"
                if child_key in record:
                    return record[child_key]
        return record.get(label)

    @classmethod
    def _profile_value(cls, field: str, value: object) -> str:
        if field in ADDRESS_FIELDS and isinstance(value, dict):
            parts = [cls._text(value.get(key)) for key in ADDRESS_COMPONENTS.values()]
            if any(parts):
                return ", ".join(part for part in parts if part)
        return cls._text(value)

    @classmethod
    def _matches_saved_value(cls, field: str, saved: object, requested: str) -> bool:
        if field in ADDRESS_FIELDS:
            components = parse_profile_address(requested)
            return isinstance(saved, dict) and all(
                cls._address_component_matches(key, saved.get(key), value)
                for key, value in components.items()
            )
        saved_value = cls._text(saved)
        if field in {"phone", "work_phone"}:
            saved_value = re.sub(r"[ ().-]", "", saved_value)
            requested = re.sub(r"[ ().-]", "", requested)
        return bool(saved_value) and saved_value == requested.strip()

    @classmethod
    def _address_component_matches(cls, key: str, saved: object, requested: str) -> bool:
        if key in {"COUNTRY", "STATE"} and isinstance(saved, dict):
            display = saved.get("displayValue") or saved.get("name")
            if isinstance(display, str) and display.strip():
                saved = display
        actual = " ".join(cls._text(saved).split())
        expected = " ".join(requested.split())
        if key != "PINCODE":
            return actual.casefold() == expected.casefold()
        return actual == expected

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
            raise RequestRejectedError("Zoho People rejected the employee profile update")

    @staticmethod
    def _text(value: object) -> str:
        if isinstance(value, dict):
            value = value.get("value", value.get("name", value.get("displayValue", "")))
        return str(value).strip() if value is not None else ""
