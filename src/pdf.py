from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
LEFT = 54
RIGHT = 54
TOP = 54
BOTTOM = 52
TEXT_WIDTH = PAGE_WIDTH - LEFT - RIGHT


@dataclass
class PdfLine:
    text: str
    style: str = "body"
    justify: bool = False


def text_to_pdf(text: str, title: str = "Legislative Intelligence") -> bytes:
    """Render lightweight Markdown as a readable, justified, paginated PDF."""
    lines = _layout(text, title)
    pages = _paginate(lines)

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # Pages tree is filled after page object identifiers are known.
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    page_ids = [6 + index * 2 for index in range(len(pages))]
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii")

    for index, page_lines in enumerate(pages):
        page_id = page_ids[index]
        content_id = page_id + 1
        page = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode("ascii")
        stream = _content_stream(page_lines, index + 1, len(pages))
        content = b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream"
        objects.extend([page, content])
    return _assemble(objects)


def _layout(text: str, title: str) -> list[PdfLine]:
    output = [PdfLine(title, "title"), PdfLine("", "blank")]
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = raw.strip()
        if not stripped:
            output.append(PdfLine("", "blank"))
            continue
        heading = re.match(r"^(#{1,6})\s*(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            value = _clean(heading.group(2))
            output.append(PdfLine(value, "heading1" if level <= 2 else "heading2"))
            continue
        bullet = stripped.startswith("- ")
        value = _clean(stripped)
        width = 88 if bullet else 96
        initial = "• " if bullet else ""
        subsequent = "  " if bullet else ""
        wrapped = textwrap.wrap(
            value[2:] if bullet else value,
            width=width,
            initial_indent=initial,
            subsequent_indent=subsequent,
            break_long_words=False,
            break_on_hyphens=False,
        ) or [""]
        for index, line in enumerate(wrapped):
            output.append(PdfLine(line, "bullet" if bullet else "body", justify=index < len(wrapped) - 1))
    return output


def _clean(value: str) -> str:
    value = re.sub(r"\*\*(.*?)\*\*", r"\1", value)
    value = re.sub(r"`([^`]*)`", r"\1", value)
    value = re.sub(r"\[([^]]+)]\(([^)]+)\)", r"\1 (\2)", value)
    return " ".join(value.split())


def _paginate(lines: list[PdfLine]) -> list[list[PdfLine]]:
    pages: list[list[PdfLine]] = []
    current: list[PdfLine] = []
    remaining = PAGE_HEIGHT - TOP - BOTTOM
    for line in lines:
        height = _line_height(line.style)
        if current and remaining - height < 0:
            pages.append(current)
            current = []
            remaining = PAGE_HEIGHT - TOP - BOTTOM
        current.append(line)
        remaining -= height
    if current:
        pages.append(current)
    return pages or [[PdfLine("Legislative Intelligence", "title")]]


def _line_height(style: str) -> int:
    return {
        "title": 24,
        "heading1": 21,
        "heading2": 18,
        "blank": 8,
        "bullet": 13,
        "body": 13,
    }.get(style, 13)


def _content_stream(lines: list[PdfLine], page: int, total: int) -> bytes:
    commands: list[bytes] = []
    y = PAGE_HEIGHT - TOP
    for line in lines:
        height = _line_height(line.style)
        if line.style == "blank":
            y -= height
            continue
        font, size, x = _font(line.style)
        y -= size
        spacing = _word_spacing(line.text, size, x) if line.justify else 0.0
        command = f"BT /{font} {size} Tf {x} {y} Td".encode("ascii")
        if spacing > 0:
            command += f" {spacing:.3f} Tw".encode("ascii")
        command += b" (" + _pdf_string(line.text) + b") Tj ET"
        commands.append(command)
        y -= max(0, height - size)
    footer = f"Page {page} of {total}"
    commands.append(
        b"BT /F3 8 Tf "
        + str(LEFT).encode("ascii")
        + b" 24 Td ("
        + _pdf_string(footer)
        + b") Tj ET"
    )
    return b"\n".join(commands)


def _font(style: str) -> tuple[str, int, int]:
    if style == "title":
        return "F2", 16, LEFT
    if style == "heading1":
        return "F2", 13, LEFT
    if style == "heading2":
        return "F2", 11, LEFT
    if style == "bullet":
        return "F1", 10, LEFT + 12
    return "F1", 10, LEFT


def _word_spacing(text: str, size: int, x: int) -> float:
    spaces = text.count(" ")
    if spaces < 2:
        return 0.0
    # Times-Roman body text averages roughly 0.47 em per character.
    estimated = len(text.encode("cp1252", errors="replace")) * size * 0.47
    available = PAGE_WIDTH - RIGHT - x
    return max(0.0, min(3.2, (available - estimated) / spaces))


def _pdf_string(value: str) -> bytes:
    encoded = value.encode("cp1252", errors="replace")
    return encoded.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _assemble(objects: list[bytes]) -> bytes:
    parts = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(sum(len(part) for part in parts))
        parts.append(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_at = sum(len(part) for part in parts)
    xref = [f"xref\n0 {len(objects) + 1}\n".encode("ascii"), b"0000000000 65535 f \n"]
    xref.extend(f"{offset:010d} 00000 n \n".encode("ascii") for offset in offsets[1:])
    trailer = (
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode("ascii")
    return b"".join(parts + xref + [trailer])
