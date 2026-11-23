from hr_ai.domain.entities.attendance import AttendanceRecord


class LopAnalyzer:
    """Calculate a pro-rated loss-of-pay estimate from attendance."""

    def analyze(self, attendance: AttendanceRecord, monthly_salary: float) -> dict[str, float]:
        unpaid_days = max(
            attendance.unpaid_days, attendance.scheduled_days - attendance.present_days
        )
        daily_rate = (
            monthly_salary / attendance.scheduled_days if attendance.scheduled_days > 0 else 0
        )
        return {
            "unpaid_days": unpaid_days,
            "daily_rate": daily_rate,
            "estimated_lop": round(unpaid_days * daily_rate, 2),
        }
