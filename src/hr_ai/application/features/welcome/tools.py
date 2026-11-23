from hr_ai.application.runtime import RuntimeServices


def welcome_message(services: RuntimeServices) -> str:
    """Generate a welcome using the externalized prompt."""
    prompt = (services.config_dir / "prompts" / "welcome.md").read_text(encoding="utf-8")
    return services.llm.generate("answer", prompt)
