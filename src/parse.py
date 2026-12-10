import re

from src.models import Document, Section

HEADER_RE = re.compile(r"^([A-Z_]+):\s*(.*)$")
SECTION_RE = re.compile(r"^SECTION\s+(\d+(?:\([a-z0-9]+\))*)\.\s+(.+?)\s*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BILL_RE = re.compile(r"^[a-z0-9-]+$")
VERSION_RE = re.compile(r"^[a-z0-9]+$")


def parse_bill(text: str, source_name: str = "bill") -> Document:
    lines = text.splitlines()
    meta: dict[str, str] = {}
    body_start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if SECTION_RE.match(stripped):
            body_start = index
            break
        match = HEADER_RE.match(stripped)
        if match:
            meta[match.group(1)] = match.group(2).strip()
    if body_start is None:
        raise ValueError(f"{source_name}: no SECTION headings found")

    missing = [key for key in ("BILL_ID", "TITLE", "VERSION", "VERSION_LABEL", "PUBLISHED") if not meta.get(key)]
    if missing:
        raise ValueError(f"{source_name}: missing {', '.join(missing)}")
    if not BILL_RE.match(meta["BILL_ID"]):
        raise ValueError(f"{source_name}: BILL_ID must use lowercase letters, numbers, and hyphens")
    if not VERSION_RE.match(meta["VERSION"]):
        raise ValueError(f"{source_name}: VERSION must use lowercase letters and numbers")
    if meta["PUBLISHED"] != "Unknown" and not DATE_RE.fullmatch(meta["PUBLISHED"]):
        raise ValueError(f"{source_name}: PUBLISHED must be YYYY-MM-DD or Unknown")

    sections: list[Section] = []
    current: tuple[str, str] | None = None
    buffer: list[str] = []

    def flush() -> None:
        if current is None:
            return
        body = "\n".join(buffer).strip()
        body = re.sub(r"\n{3,}", "\n\n", body)
        if not body:
            raise ValueError(f"{source_name}: section {current[0]} has no text")
        sections.append(
            Section(section_id=current[0], heading=current[1], text=body, position=len(sections))
        )

    for line in lines[body_start:]:
        match = SECTION_RE.match(line.strip())
        if match:
            flush()
            current = (match.group(1), match.group(2).strip().rstrip("."))
            buffer = []
        elif current is not None:
            buffer.append(line.rstrip())
    flush()

    seen: set[str] = set()
    for section in sections:
        if section.section_id in seen:
            raise ValueError(f"{source_name}: duplicate section {section.section_id}")
        seen.add(section.section_id)

    sample_flag = meta.get("SAMPLE", "false").lower() in {"true", "yes", "1"}
    return Document(
        doc_id=f"{meta['BILL_ID']}:{meta['VERSION']}",
        bill_id=meta["BILL_ID"],
        title=meta["TITLE"],
        version=meta["VERSION"],
        version_label=meta["VERSION_LABEL"],
        jurisdiction=meta.get("JURISDICTION") or "US Federal",
        published=meta["PUBLISHED"],
        source_url=meta.get("SOURCE_URL") or "https://www.govinfo.gov/app/collection/bills",
        status=meta.get("STATUS") or "Proposed sample",
        sample=sample_flag,
        notice=meta.get("NOTICE")
        or "Sample text for this proof of concept. Not an official bill and not enacted law.",
        sections=sections,
    )
