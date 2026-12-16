"""The machine-checkable rules of `docs/filing-standard.md`.

The standard is the authority; this module encodes only the parts code can check without
judgment: the fixed areas, the shape of a path, and the form of a file name. Keep the two in step.
"""

import re
from datetime import date

AREAS = (
    "Legal",
    "Taxes",
    "Insurance",
    "School",
    "Health",
    "Pets",
    "Vehicles",
    "Home",
    "Money",
    "Identity",
    "Unfiled",
)
AREAS_WITHOUT_SUBJECTS = frozenset({"Legal", "Money", "Unfiled"})
MAX_FOLDERS = 3

MATTER_NAME = re.compile(r"^\d{4}-\d{2}(-\d{2})? \S.*$")
TAX_YEAR = re.compile(r"^\d{4}$")

ALLOWED_NAME_CHARS = re.compile(r"^[A-Za-z0-9 \-&',().]+$")
DATE_PREFIX = re.compile(r"^(?P<y>\d{4})(-(?P<m>\d{2})(-(?P<d>\d{2}))?)? ")
# Dates in other forms at the start of a name, such as 03-15-2024, 3.15.24, or 20240315.
OTHER_DATE_PREFIX = re.compile(r"^(\d{1,2}[-./]\d{1,2}[-./]\d{2,4}|\d{8}|\d{4}[./]\d{1,2})\b")
COLLISION_SUFFIX = re.compile(r" \((?P<n>\d+)\)$")


def is_matter(name: str) -> bool:
    return bool(MATTER_NAME.match(name))


def name_problem(name: str) -> str | None:
    """Why `name` breaks the file name rule, or None when it follows it.

    The rule: `<date> <Source> - <Description>.pdf`, where the date is `YYYY-MM-DD`, `YYYY-MM`,
    `YYYY`, or absent.
    """
    if not name.endswith(".pdf"):
        return "the extension must be a lowercase .pdf"
    stem = name.removesuffix(".pdf")
    if not ALLOWED_NAME_CHARS.match(stem):
        return "the name contains a character the standard does not allow"
    if stem != stem.strip() or "  " in stem:
        return "the name has leading, trailing, or double spaces"

    if OTHER_DATE_PREFIX.match(stem):
        return "the date must be written YYYY-MM-DD, YYYY-MM, or YYYY"
    rest = stem
    if prefix := DATE_PREFIX.match(stem):
        if (problem := _date_problem(prefix)) is not None:
            return problem
        rest = stem[prefix.end() :]
    rest = COLLISION_SUFFIX.sub("", rest)
    source, separator, description = rest.partition(" - ")
    if not separator or not source.strip() or not description.strip():
        return "the name must be '<date> <Source> - <Description>'"
    return None


def _date_problem(prefix: re.Match[str]) -> str | None:
    year, month, day = prefix["y"], prefix["m"], prefix["d"]
    try:
        date(int(year), int(month or 1), int(day or 1))
    except ValueError:
        return f"the date prefix '{prefix.group().strip()}' is not a real date"
    return None
