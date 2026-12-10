def build_report(analysis: dict, answer: dict | None = None) -> str:
    revised = analysis["revised"]
    previous = analysis["previous"]
    summary = analysis["summary"]
    lines = [
        f"# {analysis['title']}",
        "",
        "Sample analysis for the Legislative Intelligence proof of concept.",
        "This text is not an official bill and is not enacted law.",
        "",
        f"Revised version: {revised['version_label']} ({revised['published']})",
        f"Previous version: {previous['version_label']} ({previous['published']})",
        f"Jurisdiction: {revised['jurisdiction']}",
        f"Source collection: {revised['source_url']}",
        "",
        "## AI summary",
        "",
        summary["overview"],
        "",
        "### Objectives",
    ]
    lines.extend(_points(summary["objectives"]))
    lines.extend(["", "### Provisions"])
    lines.extend(_points(summary["provisions"]))
    lines.extend(["", "### Dates"])
    lines.extend(_points(summary["dates"]))
    lines.extend(["", "### Obligations"])
    lines.extend(_points(summary["obligations"]))
    lines.extend(["", "## Version comparison", ""])
    changes = analysis["comparison"]["substantive_changes"]
    if not changes:
        lines.append("No substantive text changes between the selected versions.")
    for change in changes:
        lines.append(f"- Section {change['section_id']}: {change['summary']}")
    lines.extend(["", "## Impact", "", analysis["impact"]["disclaimer"], ""])
    for item in analysis["impact"]["items"]:
        lines.append(f"- {item['stakeholder']} (section {item['section_id']}): {item['implication']}")
        lines.append(f"  Quote: {item['quote']}")
    if answer:
        lines.extend(["", "## Question", "", answer.get("answer", "")])
        if answer.get("insufficient_evidence"):
            lines.append("")
            lines.append("Insufficient evidence.")
        for citation in answer.get("citations") or []:
            lines.append(f"- Citation section {citation['section_id']}: {citation['quote']}")
    lines.extend(
        [
            "",
            "Impact notes are inferences, not legal advice.",
            "",
        ]
    )
    return "\n".join(lines)


def _points(items: list[dict]) -> list[str]:
    if not items:
        return ["- None found in the revised text."]
    return [f"- Section {item['section_id']}: {item['text']}" for item in items]
