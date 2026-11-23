from hr_ai.application.features.leave_data.schemas import LeaveDataInput
from hr_ai.application.features.leave_eligibility.schemas import EligibilityInput
from hr_ai.application.features.lop_analysis.schemas import LopInput
from hr_ai.application.features.policy_qa.schemas import PolicyQuestionInput
from hr_ai.application.features.profile_update.schemas import ProfileUpdateInput
from hr_ai.application.features.welcome.schemas import WelcomeInput


def test_tool_schemas_never_accept_employee_identity() -> None:
    schemas = (
        WelcomeInput,
        EligibilityInput,
        LeaveDataInput,
        LopInput,
        ProfileUpdateInput,
        PolicyQuestionInput,
    )
    for schema in schemas:
        assert "employee_id" not in schema.model_json_schema().get("properties", {})
