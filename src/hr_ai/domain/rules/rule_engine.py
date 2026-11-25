from hr_ai.domain.entities.leave import LeaveBalance
from hr_ai.domain.errors import RuleConfigurationError
from hr_ai.domain.rules.rule_models import LeaveRules


class LeaveRuleEngine:
    """Apply configured leave rules to a balance and requested duration."""

    def __init__(self, rules: LeaveRules) -> None:
        self._rules = rules

    def effective_available_days(self, balance: LeaveBalance) -> float:
        """Return the usable balance after applying the configured entitlement."""
        category = self._rules.leave_categories.get(balance.leave_type)
        if category is None:
            raise RuleConfigurationError(f"No leave rules configured for {balance.leave_type!r}")
        if category.allow_carryover or category.entitlement_days is None:
            return balance.available_days
        configured_remaining = max(category.entitlement_days - balance.used_days, 0)
        return min(balance.available_days, configured_remaining)

    def check_eligibility(self, balance: LeaveBalance, requested_days: float) -> tuple[bool, str]:
        if requested_days <= 0:
            return False, "Requested duration must be positive."
        available_days = self.effective_available_days(balance)
        if requested_days > available_days:
            return False, "Requested duration exceeds the available balance."
        return True, "Request is within the available configured balance."
