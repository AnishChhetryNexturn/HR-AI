"""Load and match organization-configured compensation resource links."""

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from hr_ai.application.runtime import RuntimeServices


def load_resources(config_dir: Path) -> list[dict[str, Any]]:
    """Load curated resources from the application configuration directory."""
    path = config_dir / "compensation_resources.yaml"
    with path.open(encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict) or not isinstance(data.get("resources"), list):
        raise ValueError(f"Compensation resource configuration {path} must define resources")
    resources: list[dict[str, Any]] = []
    for entry in data["resources"]:
        if not isinstance(entry, dict):
            continue
        title, aliases = entry.get("title"), entry.get("aliases")
        if (
            isinstance(title, str)
            and title.strip()
            and isinstance(aliases, list)
            and all(isinstance(alias, str) for alias in aliases)
        ):
            resources.append(entry)
    return resources


def find_requested_resource(services: RuntimeServices, message: str) -> dict[str, Any] | None:
    """Find the most specific configured resource mentioned by the request."""
    normalized = _normalize(message)
    if not normalized or re.search(r"\b(?:policy|eligible|eligibility|how much)\b", normalized):
        return None
    matches: list[tuple[int, dict[str, Any]]] = []
    for resource in load_resources(services.config_dir):
        for alias in resource["aliases"]:
            normalized_alias = _normalize(alias)
            if normalized_alias and re.search(rf"\b{re.escape(normalized_alias)}\b", normalized):
                matches.append((len(normalized_alias), resource))
    return max(matches, key=lambda match: match[0])[1] if matches else None


def format_resource_response(resource: dict[str, Any]) -> str:
    """Format a verified link, or explain that an approved URL is not configured."""
    title = resource["title"].strip()
    url = resource.get("url")
    if not isinstance(url, str) or not _is_safe_url(url):
        return f"I don't have a verified link for **{title}** yet. Please contact HR."
    safe_title = title.replace("[", "\\[").replace("]", "\\]")
    safe_url = url.replace("(", "%28").replace(")", "%29")
    return f"Here is the [**{safe_title}**]({safe_url})."


def _is_safe_url(value: str) -> bool:
    if not value or value != value.strip() or re.search(r"[\s\x00-\x1f]", value):
        return False
    parsed = urlsplit(value)
    if parsed.scheme == "https":
        return bool(parsed.netloc)
    return not parsed.scheme and value.startswith("/") and not value.startswith("//")


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", value.casefold())).strip()
