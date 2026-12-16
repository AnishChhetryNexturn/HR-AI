"""Load the HR contact workbook from a configured local path."""

from pathlib import Path
from tempfile import NamedTemporaryFile


def read_contact_workbook(path: str) -> bytes:
    return Path(path).read_bytes()


def replace_contact_workbook(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".hr-contacts-", delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(content)
            staged.close()
            temporary.replace(path)
        finally:
            staged.close()
            temporary.unlink(missing_ok=True)
