from pathlib import Path

import pytest

from hr_ai.domain.entities.leave import LeaveBalance
from hr_ai.domain.errors import ValidationError
from hr_ai.domain.rules.rule_engine import LeaveRuleEngine
from hr_ai.domain.rules.rule_loader import load_yaml_model
from hr_ai.domain.rules.rule_models import FieldPolicy, LeaveCategoryRule, LeaveRules
from hr_ai.domain.services.change_validator import ChangeValidator
from hr_ai.domain.services.eligibility_service import EligibilityService

ROOT = Path(__file__).parents[2]


def test_eligibility_uses_configured_entitlement() -> None:
    rules = LeaveRules(
        version="test",
        leave_categories={"test": LeaveCategoryRule(entitlement_days=10)},
    )
    service = EligibilityService(LeaveRuleEngine(rules))
    balance = LeaveBalance(
        employee_id="person",
        leave_type="test",
        available_days=9,
        used_days=8,
    )
    result = service.evaluate(balance, 3)
    assert result["eligible"] is False
    assert result["available_days"] == 2


def test_eligibility_can_trust_the_hrms_available_balance() -> None:
    rules = LeaveRules(
        version="test",
        leave_categories={"annual": LeaveCategoryRule()},
    )
    service = EligibilityService(LeaveRuleEngine(rules))
    balance = LeaveBalance(
        employee_id="person",
        leave_type="annual",
        available_days=9,
        used_days=8,
    )

    result = service.evaluate(balance, 9)

    assert result["eligible"] is True
    assert result["available_days"] == 9


def test_change_validator_rejects_fields_not_configured() -> None:
    policy = load_yaml_model(ROOT / "config" / "field_policy.yaml", FieldPolicy)
    with pytest.raises(ValidationError):
        ChangeValidator(policy).validate({"salary": "100"})
