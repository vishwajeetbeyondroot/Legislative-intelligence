from __future__ import annotations


def build_context_pack(analysis: dict, max_chars: int = 24000) -> str:
    """Build a portable, source-grounded context pack for the selected document."""
    document = analysis["revised"]
    summary = analysis["summary"]
    lines = [
        "# Legislative document context",
        "",
        "## Document",
        f"- Title: {document['title']}",
        f"- Bill/document ID: {document['bill_id']}",
        f"- Version: {document['version_label']} ({document['version']})",
        f"- Published: {document['published']}",
        f"- Jurisdiction/source type: {document['jurisdiction']}",
        f"- Status: {document['status']}",
    ]
    if document.get("source_url"):
        lines.append(f"- Source: {document['source_url']}")
    lines.extend(
        [
            "",
            "## Usage instruction",
            "Answer only from the source excerpts below. Cite the section ID for every factual claim. "
            "If the excerpts do not support an answer, say that the document lacks sufficient evidence.",
            "",
            "## Grounded overview",
            summary.get("overview", "No overview was generated."),
        ]
    )
    for label, key in (
        ("Key provisions", "provisions"),
        ("Objectives", "objectives"),
        ("Dates and deadlines", "dates"),
        ("Obligations", "obligations"),
    ):
        lines.extend(["", f"## {label}"])
        items = summary.get(key) or []
        if not items:
            lines.append("- None identified in the extracted text.")
        for item in items:
            lines.append(f"- Section {item['section_id']} ({item.get('heading', '')}): {item['text']}")

    lines.extend(["", "## Source excerpts"])
    used = len("\n".join(lines))
    included = 0
    for section in document.get("sections", []):
        block = (
            f"\n### Section {section['section_id']} — {section['heading']}\n"
            f"{section['text'].strip()}\n"
        )
        if used + len(block) > max_chars:
            remaining = max_chars - used
            if remaining > 240:
                lines.append(block[:remaining].rstrip() + "\n[Excerpt truncated to context limit.]")
                included += 1
            lines.extend(["", "_Additional sections omitted because the context size limit was reached._"])
            break
        lines.append(block.rstrip())
        used += len(block)
        included += 1
    if included == 0:
        lines.append("No extracted sections are available.")
    return "\n".join(lines).strip() + "\n"
