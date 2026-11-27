import json
import string


class FakeLLM:
    """Deterministic local model supporting scripts and basic intent routing."""

    def __init__(self, scripted: dict[str, str] | None = None) -> None:
        self.scripted = scripted or {}
        self.calls: list[tuple[str, str]] = []

    def generate(self, role: str, prompt: str) -> str:
        self.calls.append((role, prompt))
        if role in self.scripted:
            return self.scripted[role]
        if role == "router":
            return self._route(prompt)
        if role == "verifier":
            return "supported"
        if role == "answer":
            if "POLICY_EXCERPTS:\n" not in prompt:
                return "Welcome. I can help with supported HR requests."
            excerpt_text = prompt.partition("POLICY_EXCERPTS:\n")[2]
            citations = [
                line.partition("]")[0][1:]
                for line in excerpt_text.splitlines()
                if line.startswith("[") and "]" in line
            ]
            return f"{excerpt_text} Citations: {', '.join(f'[{item}]' for item in citations)}"
        return "Welcome. I can help with supported HR requests."

    @staticmethod
    def _route(prompt: str) -> str:
        raw_message = prompt.partition("CURRENT_USER_MESSAGE_JSON:")[2].strip()
        message = json.loads(raw_message)["message"].lower() if raw_message else ""
        raw_history = prompt.partition("CONVERSATION_HISTORY:")[2].partition(
            "\nCURRENT_USER_MESSAGE_JSON:"
        )[0]
        history = json.loads(raw_history) if raw_history else []
        raw_examples = prompt.partition("INTENT_EXAMPLES:")[2].partition("\n")[0]
        config = json.loads(raw_examples) if raw_examples else {}
        examples = config.get("intents", config)
        punctuation = str.maketrans("", "", string.punctuation)
        ignored_terms = set(config.get("ignore_terms", []))
        message_terms = set(message.translate(punctuation).split()) - ignored_terms
        fallback = "out_of_scope" if "out_of_scope" in examples else next(iter(examples), "")

        def find_best(terms: set[str]) -> tuple[str, int]:
            best_intent = fallback
            best_score = 0
            for intent, intent_config in examples.items():
                score = 0
                for example in intent_config.get("examples", []):
                    example_terms = (
                        set(example.lower().translate(punctuation).split()) - ignored_terms
                    )
                    score = max(score, len(terms & example_terms))
                if score > best_score:
                    best_score = score
                    best_intent = intent
            return best_intent, best_score

        best_intent, best_score = find_best(message_terms)
        if best_score == 0:
            previous_user_message = next(
                (item["content"] for item in reversed(history) if item.get("role") == "user"),
                "",
            )
            previous_terms = (
                set(previous_user_message.lower().translate(punctuation).split()) - ignored_terms
            )
            best_intent, _ = find_best(message_terms | previous_terms)
        return best_intent


def parse_scripted_responses(raw: str | None) -> dict[str, str]:
    """Parse optional JSON response scripts used by local tests."""
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in parsed.items()
    ):
        raise ValueError("Fake LLM script must be a JSON object of string responses")
    return parsed
