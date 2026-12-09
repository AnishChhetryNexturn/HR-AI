"""Match user input against choices from a Zoho reporting lookup."""

import re

REPORTING_LEAD_FIELDS = frozenset({"reporting_lead", "project_lead"})


def match_reporting_leads(options: dict[str, str], query: str, *, field: str) -> dict[str, str]:
    query = query.strip().casefold()
    if query in options:
        return {query: options[query]}
    exact = {
        option_id: label
        for option_id, label in options.items()
        if query == label.casefold()
        or (
            field == "project_lead"
            and query.isdecimal()
            and query == label.partition(" - ")[0].strip()
        )
    }
    if exact or "@" in query or query.isdecimal():
        return exact

    terms = re.findall(r"[^\W_]+", query)
    if not terms:
        return {}
    matches = {}
    for option_id, label in options.items():
        name = label.partition("@")[0]
        words = re.findall(r"[^\W_]+", name.casefold())
        if all(any(word.startswith(term) for word in words) for term in terms):
            matches[option_id] = label
    return matches
