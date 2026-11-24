from dataclasses import dataclass

@dataclass
class Employee:
    employee_id: str
    first_name: str
    last_name: str
    email: str
    hrms_record_id: str | None = None
    department: str | None = None
    designation: str | None = None
    employment_status: str | None = None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()
        