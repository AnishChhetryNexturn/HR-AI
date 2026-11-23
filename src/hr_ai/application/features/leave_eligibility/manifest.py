from hr_ai.application.registry import FeatureManifest

MANIFEST = FeatureManifest(
    name="leave_eligibility",
    intent="leave_eligibility",
    description="Check a requested leave duration against configured balance.",
)
