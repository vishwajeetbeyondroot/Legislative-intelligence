import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed

from src.models import Document, Section

USER_AGENT = "LegislativeIntelligencePoC/1.0 (public bill text analysis)"
VERSIONS = (
    ("ih", "Introduced in House"),
    ("rh", "Reported in House"),
    ("eh", "Engrossed in House"),
    ("enr", "Enrolled"),
    ("is", "Introduced in Senate"),
    ("rs", "Reported in Senate"),
    ("es", "Engrossed in Senate"),
    ("pcs", "Placed on Calendar in Senate"),
)
LABELS = dict(VERSIONS)
HOUSE_VERSIONS = ("ih", "rh", "eh", "enr")
SENATE_VERSIONS = ("is", "rs", "es", "pcs", "enr")
HOUSE_KINDS = {"hr", "hjres", "hconres", "hres"}
SENATE_KINDS = {"s", "sjres", "sconres", "sres"}


def package_id(congress: int, kind: str, number: int, version: str) -> str:
    return f"BILLS-{int(congress)}{kind.lower()}{int(number)}{version.lower()}"


def xml_url(package: str) -> str:
    return f"https://www.govinfo.gov/content/pkg/{package}/xml/{package}.xml"


def details_url(package: str) -> str:
    return f"https://www.govinfo.gov/app/details/{package}"


def is_uslm(payload: bytes | str) -> bool:
    """True for GovInfo bill, resolution, and amendment XML, not an HTML error page."""
    if isinstance(payload, str):
        head = payload[:12000].lstrip().lower()
        markers = ("<bill", "<resolution", "<amendment-doc")
        html = "<!doctype html"
    else:
        head = payload[:12000].lstrip().lower()
        markers = (b"<bill", b"<resolution", b"<amendment-doc")
        html = b"<!doctype html"
    if head.startswith(html):
        return False
    return any(marker in head for marker in markers)


def download_xml(package: str, timeout: int = 15) -> bytes | None:
    attempts = (timeout, 45) if timeout < 45 else (timeout,)
    payload = b""
    for index, attempt_timeout in enumerate(attempts):
        request = urllib.request.Request(xml_url(package), headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=attempt_timeout) as response:
                payload = response.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code == 403:
                raise PermissionError("GovInfo refused the package download (HTTP 403).") from exc
            raise
        except TimeoutError:
            if index == len(attempts) - 1:
                raise
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", exc))
            timed_out = isinstance(exc.reason, TimeoutError) or "timed out" in reason.lower()
            if "10013" in reason and index < len(attempts) - 1:
                continue
            if not timed_out or index == len(attempts) - 1:
                raise
    if not is_uslm(payload):
        return None
    return payload


def fetch_bill(
    congress: int,
    kind: str,
    number: int,
    extra_versions: list[str] | None = None,
    only_versions: list[str] | None = None,
) -> tuple[list[Document], list[str]]:
    kind = kind.lower().strip()
    if not re.fullmatch(r"[a-z]+", kind):
        raise ValueError("Bill type must be letters, such as hr or s.")
    notes: list[str] = []
    timed_out: list[str] = []
    documents: list[Document] = []
    jobs = {}
    if kind in HOUSE_KINDS:
        candidates = HOUSE_VERSIONS
    elif kind in SENATE_KINDS:
        candidates = SENATE_VERSIONS
    else:
        candidates = tuple(LABELS)
    version_specs = [(version, LABELS.get(version, version.upper())) for version in (only_versions or candidates)]
    known = {version for version, _label in version_specs}
    for version in extra_versions or []:
        cleaned = version.lower().strip()
        if re.fullmatch(r"[a-z]+", cleaned) and cleaned not in known:
            version_specs.append((cleaned, cleaned.upper()))
            known.add(cleaned)
    with ThreadPoolExecutor(max_workers=min(8, len(version_specs))) as pool:
        for version, label in version_specs:
            package = package_id(congress, kind, number, version)
            jobs[pool.submit(_load_version, package, version, label, congress, kind, number)] = package
        for future in as_completed(jobs):
            package = jobs[future]
            try:
                document = future.result()
            except ValueError as exc:
                notes.append(f"{package}: {exc}")
                continue
            except PermissionError as exc:
                if str(exc) not in notes:
                    notes.append(str(exc))
                continue
            except TimeoutError:
                timed_out.append(package)
                continue
            except Exception as exc:
                notes.append(f"{package}: {exc}")
                continue
            if document is not None:
                documents.append(document)
    documents.sort(key=lambda item: item.published)
    if not documents:
        if timed_out:
            notes.append("GovInfo timed out while retrieving this bill. Please retry.")
        elif not notes:
            notes.append("GovInfo has no published XML for that bill number.")
    return documents, notes


def _load_version(package: str, version: str, label: str, congress: int, kind: str, number: int) -> Document | None:
    payload = download_xml(package)
    if not payload:
        return None
    return parse_uslm(
        payload.decode("utf-8", errors="replace"),
        package=package,
        version=version,
        version_label=label,
        congress=congress,
        kind=kind,
        number=number,
    )


def parse_uslm(
    xml_text: str,
    package: str,
    version: str,
    version_label: str,
    congress: int,
    kind: str,
    number: int,
) -> Document:
    cleaned = re.sub(r"<!DOCTYPE[^>]*>", "", xml_text)
    cleaned = re.sub(r"<\?xml-stylesheet[^?]*\?>", "", cleaned)
    root = ET.fromstring(cleaned)
    title = _dc(root, "title")
    published = _published(root)
    official = _plain(_find(root, "official-title"))
    if title and ":" in title:
        short_title = title.split(":", 1)[1].strip()
    else:
        short_title = official or title or f"{kind.upper()} {number}"
    sections = _sections(root)
    if not sections:
        raise ValueError(f"{package} has no numbered sections")
    stage = (root.attrib.get("bill-stage") or version_label).replace("-", " ")
    return Document(
        doc_id=f"{kind}{number}-{congress}:{version}",
        bill_id=f"{kind}{number}-{congress}",
        title=short_title,
        version=version,
        version_label=version_label,
        jurisdiction="US Federal",
        published=published,
        source_url=details_url(package),
        status=stage,
        sample=False,
        notice=(
            f"Official title: {official} "
            f"Retrieved from GovInfo package {package}."
        ).strip(),
        sections=sections,
    )


def render_store_text(document: Document) -> str:
    header = [
        f"BILL_ID: {document.bill_id}",
        f"TITLE: {document.title}",
        f"VERSION: {document.version}",
        f"VERSION_LABEL: {document.version_label}",
        f"JURISDICTION: {document.jurisdiction}",
        f"PUBLISHED: {document.published}",
        f"SOURCE_URL: {document.source_url}",
        f"STATUS: {document.status}",
        "SAMPLE: false",
        f"NOTICE: {' '.join(document.notice.split())}",
        "",
    ]
    body = []
    for section in document.sections:
        heading = section.heading.strip().rstrip(".")
        body.append(f"SECTION {section.section_id}. {heading}.")
        body.append(" ".join(section.text.split()))
        body.append("")
    return "\n".join(header + body)


def _sections(root: ET.Element) -> list[Section]:
    body = _find(root, "legis-body")
    if body is None:
        body = root
    found: list[ET.Element] = []

    def walk(element: ET.Element, inside: bool) -> None:
        for child in list(element):
            if _local(child.tag) == "section" and not inside:
                found.append(child)
            elif _local(child.tag) != "section":
                walk(child, inside)

    walk(body, False)
    sections: list[Section] = []
    seen: set[str] = set()
    for position, element in enumerate(found, start=1):
        enum = _plain(_child(element, "enum")).rstrip(".")
        match = re.search(r"\d+(?:\([a-z0-9]+\))*", enum)
        section_id = match.group(0) if match else str(position)
        if section_id in seen:
            section_id = f"{section_id}-{position}"
        seen.add(section_id)
        heading = _plain(_child(element, "header")) or "Untitled"
        text = _section_text(element)
        if not text:
            continue
        sections.append(Section(section_id=section_id, heading=heading, text=text, position=len(sections)))
    return sections


def _section_text(element: ET.Element) -> str:
    parts: list[str] = []
    for child in list(element):
        if _local(child.tag) in {"enum", "header"}:
            if child.tail:
                parts.append(child.tail)
            continue
        parts.append(_render(child))
        if child.tail:
            parts.append(child.tail)
    return _clean("".join(parts))


STRUCTURAL = {
    "subsection",
    "paragraph",
    "subparagraph",
    "clause",
    "subclause",
    "item",
    "header",
    "enum",
    "text",
    "quoted-block",
    "continuation-text",
}


def _render(node: ET.Element) -> str:
    tag = _local(node.tag)
    if tag in {"pagebreak", "toc"}:
        return ""
    if tag == "quote":
        inner = (node.text or "") + "".join(_render(child) + (child.tail or "") for child in list(node))
        return ' "' + _clean(inner) + '"'
    parts = [node.text or ""]
    for child in list(node):
        parts.append(_render(child))
        parts.append(child.tail or "")
    rendered = "".join(parts)
    if tag in STRUCTURAL:
        return f" {rendered} "
    return rendered


def _published(root: ET.Element) -> str:
    dated = _dc(root, "date")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dated or ""):
        return dated
    found = []
    for element in root.iter():
        raw = element.attrib.get("date") or ""
        if re.fullmatch(r"\d{8}", raw):
            found.append(f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}")
    if not found:
        return "Unknown"
    return max(found)


def _dc(root: ET.Element, name: str) -> str:
    for element in root.iter():
        if _local(element.tag) == name and element.text:
            return " ".join(element.text.split())
    return ""


def _find(root: ET.Element, name: str) -> ET.Element | None:
    for element in root.iter():
        if _local(element.tag) == name:
            return element
    return None


def _child(element: ET.Element, name: str) -> ET.Element | None:
    for child in list(element):
        if _local(child.tag) == name:
            return child
    return None


def _plain(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return _clean("".join(element.itertext()))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag
