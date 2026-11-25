from app.domain.models.employee import Employee
from app.domain.ports.hrms_provider import HRMSProvider


class EmployeeService:
    """
    Application service responsible for employee-related use cases.
    """

    def __init__(self, hrms_provider: HRMSProvider):
        self.hrms_provider = hrms_provider

    async def get_employee_profile(self, employee_id: str) -> Employee:
        """
        Retrieve an employee's profile using the configured HRMS provider.
        """

        if not employee_id or not employee_id.strip():
            raise ValueError("Employee ID cannot be empty.")

        employee_id = employee_id.strip()

        employee = await self.hrms_provider.get_employee(employee_id)

        return employee
