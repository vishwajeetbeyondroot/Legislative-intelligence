import hashlib
import html
import io
import re
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

from src.govinfo import parse_uslm, render_store_text
from src.models import Document, Section
from src.parse import parse_bill

LINE_HEADING = re.compile(
    r"^(?:SECTION|SEC\.|Sec\.)\s+(\d+(?:\([a-z0-9]+\))*)\.\s+(.+?)\s*$",
    re.M,
)
NUMBERED_HEADING = re.compile(
    r"^(\d+(?:\([a-z0-9]+\))*)\.\s+([A-Z][^.\n]{2,70})\s*$",
    re.M,
)
PACKAGE_RE = re.compile(
    r"(\d{3})(hr|s|hres|sres|hjres|sjres|hconres|sconres)(\d+)(ih|rh|eh|enr|is|rs|es|pcs)?",
    re.I,
)
VERSION_RE = re.compile(r"(?:^|[-_\s])(ih|rh|eh|enr|is|rs|es|pcs)$", re.I)
DATE_RE = re.compile(
    r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}|\d{4}-\d{2}-\d{2})\b"
)
MONTHS = {
    "january": "01",
    "february": "02",
    "march": "03",
    "april": "04",
    "may": "05",
    "june": "06",
    "july": "07",
    "august": "08",
    "september": "09",
    "october": "10",
    "november": "11",
    "december": "12",
}


def preprocess(payload: bytes, filename: str) -> Document:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return document_from_text(pdf_text(payload), filename, "PDF")
    if suffix == ".docx":
        return document_from_text(docx_text(payload), filename, "Word")
    if suffix in {".html", ".htm"}:
        return document_from_text(html_text(payload), filename, "HTML")
    if suffix == ".xml":
        xml_text = _decode(payload)
        from src.govinfo import is_uslm

        if is_uslm(xml_text):
            return _from_bill_xml(xml_text, filename)
        return document_from_text(html_text(payload), filename, "XML")
    text = _decode(payload)
    if "BILL_ID:" in text and re.search(r"^SECTION\s+\d+", text, re.M):
        return parse_bill(text, filename)
    return document_from_text(text, filename, "text")


def store_text(document: Document) -> str:
    return render_store_text(document)


def pdf_text(payload: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF support is not installed. Run pip install -r requirements.txt.") from exc
    try:
        reader = PdfReader(io.BytesIO(payload))
    except Exception as exc:
        raise ValueError(f"The PDF could not be read ({exc.__class__.__name__}).") from exc
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    text = "\n\n".join(part.strip() for part in pages if part and part.strip())
    if not text.strip():
        raise ValueError("This PDF has no extractable text. Use a text-based PDF, or upload the XML or text version.")
    return text


def docx_text(payload: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
        xml_bytes = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("The Word file could not be read.") from exc
    root = ET.fromstring(xml_bytes)
    paragraphs = []
    for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        pieces = [
            node.text or ""
            for node in paragraph.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")
        ]
        line = "".join(pieces).strip()
        if line:
            paragraphs.append(line)
    if not paragraphs:
        raise ValueError("The Word file has no extractable text.")
    return "\n".join(paragraphs)


def html_text(payload: bytes | str) -> str:
    raw = payload if isinstance(payload, str) else _decode(payload)
    text = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = re.sub(r"(?i)</(div|h1|h2|h3|li|tr)\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def document_from_text(text: str, filename: str, kind: str) -> Document:
    cleaned = text.replace("\x00", " ").strip()
    if not cleaned:
        raise ValueError(f"{filename} has no extractable text.")
    sections = _sections_from_text(cleaned)
    bill_id, version = _identity(filename, cleaned)
    title = _title(cleaned, filename)
    published = _published(cleaned)
    return Document(
        doc_id=f"{bill_id}:{version}",
        bill_id=bill_id,
        title=title,
        version=version,
        version_label=f"Uploaded {kind}",
        jurisdiction="Uploaded file",
        published=published,
        source_url="",
        status=f"Preprocessed {kind}",
        sample=False,
        notice=f"Preprocessed from {Path(filename).name}. Sections were taken from the extracted {kind} text.",
        sections=sections,
    )


def _from_bill_xml(xml_text: str, filename: str) -> Document:
    congress, kind, number, version = _package_parts(xml_text, filename)
    return parse_uslm(
        xml_text,
        package=Path(filename).stem,
        version=version,
        version_label=version.upper(),
        congress=congress,
        kind=kind,
        number=number,
    )


def _package_parts(xml_text: str, filename: str) -> tuple[int, str, int, str]:
    match = PACKAGE_RE.search(xml_text[:2500]) or PACKAGE_RE.search(filename)
    if not match:
        raise ValueError(f"{filename} is XML but does not identify a bill number.")
    congress, kind, number, version = match.groups()
    return int(congress), kind.lower(), int(number), (version or "up").lower()


def _sections_from_text(text: str) -> list[Section]:
    found = _heading_spans(text)
    sections: list[Section] = []
    seen: set[str] = set()
    if found:
        for index, (section_id, heading, start, end) in enumerate(found):
            if section_id in seen:
                section_id = f"{section_id}-{index + 1}"
            seen.add(section_id)
            body = " ".join(text[start:end].split())
            if not body:
                body = heading
            sections.append(Section(section_id, heading[:120], body, len(sections)))
        return sections
    words = text.split()
    step = 180
    for index in range(0, len(words), step):
        body = " ".join(words[index : index + step])
        number = index // step + 1
        sections.append(Section(str(number), f"Part {number}", body, len(sections)))
    return sections


def _heading_spans(text: str) -> list[tuple[str, str, int, int]]:
    found: list[tuple[int, str, str, int]] = []
    for pattern in (LINE_HEADING, NUMBERED_HEADING):
        for match in pattern.finditer(text):
            heading = match.group(2).strip(" .")
            if not _usable_heading(heading):
                continue
            found.append((match.start(), match.group(1), heading, match.end()))
    if not found:
        return []
    found.sort(key=lambda item: item[0])
    spans = []
    for index, (_start, section_id, heading, content_start) in enumerate(found):
        content_end = found[index + 1][0] if index + 1 < len(found) else len(text)
        if content_end <= content_start:
            continue
        spans.append((section_id, heading, content_start, content_end))
    return spans


def _usable_heading(heading: str) -> bool:
    words = heading.split()
    if not words or len(words) > 14:
        return False
    lowered = heading.lower()
    if lowered.startswith("of ") or " shall " in f" {lowered} " or " is amended" in lowered:
        return False
    return True


def _identity(filename: str, text: str) -> tuple[str, str]:
    stem = Path(filename).stem
    package = PACKAGE_RE.search(stem)
    if package:
        congress, kind, number, version = package.groups()
        return f"{kind.lower()}{number}-{congress}", (version or "up").lower()
    version_match = VERSION_RE.search(stem)
    version = version_match.group(1).lower() if version_match else ""
    base = stem[: version_match.start()] if version_match else stem
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:48] or "upload"
    if not version:
        version = "u" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]
    return slug, version


def _title(text: str, filename: str) -> str:
    for line in text.splitlines():
        cleaned = " ".join(line.split())
        if len(cleaned) >= 8:
            return cleaned[:160]
    return Path(filename).stem


def _published(text: str) -> str:
    match = DATE_RE.search(text[:2000])
    if not match:
        return date.today().isoformat()
    raw = match.group(1)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    month, day, year = raw.replace(",", "").split()
    return f"{year}-{MONTHS[month.lower()]}-{int(day):02d}"


def _decode(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("utf-8", errors="replace")
