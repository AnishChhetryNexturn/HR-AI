from hr_ai.application.runtime import RuntimeServices


def refusal_response(services: RuntimeServices) -> str:
    """Load the configured response used when a request cannot be supported."""
    return (services.config_dir / "prompts" / "refusal.md").read_text(encoding="utf-8").strip()
