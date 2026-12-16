"""Read and format HR contact records from the configured workbook."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO

from python_calamine import CalamineError, CalamineWorkbook

from hr_ai.application.runtime import RuntimeServices
from hr_ai.infrastructure.hr_contacts_workbook import read_contact_workbook

_HEADERS = ("Q1-Category", "Q2-Subcategory", "Queue", "SPOC- L2 reply", "Escalation - Level 3")


@dataclass(frozen=True)
class Contact:
    category: str
    topic: str
    queue: str
    owner: str
    escalation: str


@lru_cache(maxsize=1)
def _parse_contacts(content: bytes, *, strict: bool = False) -> dict[str, Contact]:
    contacts = {}
    with CalamineWorkbook.from_filelike(BytesIO(content)) as workbook:
        for sheet_name in workbook.sheet_names:
            rows = iter(workbook.get_sheet_by_name(sheet_name).iter_rows())
            headers = [str(cell).strip() for cell in next(rows, [])]
            if not all(header in headers for header in _HEADERS):
                continue
            columns = [headers.index(header) for header in _HEADERS]
            if strict and any(headers.count(header) != 1 for header in _HEADERS):
                raise ValueError(f"Sheet {sheet_name} has duplicate contact headers.")
            for index, row in enumerate(rows, start=2):
                values = tuple(
                    " ".join(str(row[i]).split()) if i < len(row) else "" for i in columns
                )
                contact = Contact(*values)
                if contact.category and contact.topic and (contact.owner or contact.queue):
                    key = sha256(repr(values).casefold().encode()).hexdigest()[:24]
                    contacts[key] = contact
                elif strict and any(values):
                    raise ValueError(
                        f"Sheet {sheet_name}, row {index} needs a category, subcategory, "
                        "and a queue or point of contact."
                    )
    if strict and not contacts:
        raise ValueError("The workbook needs the HR contact headers and at least one contact.")
    return contacts


def validate_contact_workbook(content: bytes) -> dict[str, Contact]:
    return _parse_contacts(content, strict=True)


def load_contacts(services: RuntimeServices) -> dict[str, Contact]:
    path = services.settings.hr_contacts_workbook
    if not path:
        return {}
    try:
        return _parse_contacts(read_contact_workbook(path))
    except (OSError, CalamineError, ValueError):
        return {}


def contact_reply(services: RuntimeServices, operation: dict[str, object]) -> str:
    key = operation.get("contact_id")
    contact = load_contacts(services).get(key) if isinstance(key, str) else None
    if contact is None:
        return ""
    details = [f"**HR contact for {contact.topic}**"]
    if contact.owner:
        details.append(f"- Point of contact — {contact.owner}")
    if contact.queue:
        details.append(f"- Queue — {contact.queue}")
    if operation.get("escalation") is True and contact.escalation:
        details.append(f"- Escalation — {contact.escalation}")
    return "\n".join(details)
