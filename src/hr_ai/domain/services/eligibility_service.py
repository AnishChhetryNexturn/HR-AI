from hr_ai.domain.entities.leave import LeaveBalance
from hr_ai.domain.rules.rule_engine import LeaveRuleEngine


class EligibilityService:
    """Evaluate leave eligibility without language-model decisions."""

    def __init__(self, engine: LeaveRuleEngine) -> None:
        self._engine = engine

    def evaluate(
        self, balance: LeaveBalance, requested_days: float
    ) -> dict[str, str | bool | float]:
        eligible, reason = self._engine.check_eligibility(balance, requested_days)
        return {
            "eligible": eligible,
            "reason": reason,
            "available_days": self._engine.effective_available_days(balance),
            "requested_days": requested_days,
        }
