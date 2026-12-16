"""Load configured Zoho People destinations and format chat referrals."""

import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml

HR_REFERRAL = (
    "I don't support that request through chat. Please contact HR for further clarification."
)


def load_resources(config_dir: Path) -> dict[str, dict[str, str]]:
    path = config_dir / "compensation_resources.yaml"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict) or not isinstance(data.get("resources"), list):
        raise ValueError(f"Zoho destination configuration {path} must define resources")

    resources = {}
    for entry in data["resources"]:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid Zoho destination in {path}")
        destination_id, title, url = (entry.get(key) for key in ("id", "title", "url"))
        if (
            not isinstance(destination_id, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", destination_id)
            or destination_id in resources
            or not isinstance(title, str)
            or not title.strip()
            or not isinstance(url, str)
            or not _is_safe_url(url)
            or not isinstance(entry.get("description", ""), str)
        ):
            raise ValueError(f"Invalid or duplicate Zoho destination in {path}")
        resources[destination_id] = entry
    return resources


def format_resource_response(resource: dict[str, str] | None, *, contact: str = "") -> str:
    if resource is None:
        return (
            f"I don't support that request through chat.\n\n{contact}" if contact else HR_REFERRAL
        )
    title = resource["title"].replace("[", "").replace("]", "")
    url = resource["url"].replace("(", "%28").replace(")", "%29")
    if contact:
        return (
            "I don't support that request through chat. "
            f"You can visit [**{title}**]({url}) in Zoho People.\n\n{contact}"
        )
    return (
        "I don't support that request through chat. "
        f"You can visit [**{title}**]({url}) in Zoho People "
        "or contact HR for further clarification."
    )


def _is_safe_url(value: str) -> bool:
    if re.search(r"[\s\\\x00-\x1f]", value):
        return False
    parsed = urlsplit(value)
    return (
        parsed.scheme == "https"
        and parsed.netloc == "people.zoho.in"
        and bool(parsed.path.strip("/"))
    )
