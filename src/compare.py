import difflib
import html
import re

from src.models import Document, Section

TOKEN_RE = re.compile(r"\s+")


def section_sort_key(section_id: str) -> tuple:
    match = re.match(r"(\d+)(.*)", section_id)
    if not match:
        return (10**9, section_id)
    return (int(match.group(1)), match.group(2))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _display(tokens: list[str]) -> str:
    text = " ".join(tokens).strip()
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return text


def _tail(shorter: str, longer: str) -> str:
    """Words added onto a shared prefix, ignoring a trailing punctuation mark."""
    base = shorter.rstrip(".,;:")
    if not base or not longer.startswith(base) or len(longer) <= len(shorter):
        return ""
    return longer[len(base) :].strip(" .,;:")


def _clip(text: str, limit: int = 180) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _windowed(tokens: list[str], kinds: list[str], limit: int = 160, radius: int = 40) -> str:
    """Render the changed words and a little context, instead of an entire section."""
    if len(tokens) <= limit:
        return _render(tokens, kinds)
    changed = [index for index, kind in enumerate(kinds) if kind != "same"]
    if not changed:
        return _render(tokens[:limit], kinds[:limit]) + " …"
    start = max(0, changed[0] - radius)
    end = min(len(tokens), max(changed[-1] + radius + 1, start + 80))
    if end - start > limit:
        end = start + limit
    prefix = "… " if start else ""
    suffix = " …" if end < len(tokens) else ""
    return prefix + _render(tokens[start:end], kinds[start:end]) + suffix


def _render(tokens: list[str], kinds: list[str]) -> str:
    parts: list[str] = []
    for token, kind in zip(tokens, kinds):
        escaped = html.escape(token)
        if kind == "del":
            parts.append(f'<span class="del">{escaped}</span>')
        elif kind == "add":
            parts.append(f'<span class="add">{escaped}</span>')
        else:
            parts.append(escaped)
    return " ".join(parts) if parts else ""


def _missing(which: str) -> str:
    return f'<p class="missing">Not in the {html.escape(which)} version.</p>'


def _change(
    section: Section,
    change_type: str,
    summary: str,
    previous_quote: str,
    revised_quote: str,
    substantive: bool,
) -> dict:
    return {
        "type": change_type,
        "summary": summary,
        "previous_quote": previous_quote,
        "revised_quote": revised_quote,
        "section_id": section.section_id,
        "heading": section.heading,
        "substantive": substantive,
        "source": "diff",
    }


def _diff_pair(previous: Section, revised: Section) -> dict:
    previous_tokens = previous.text.split()
    revised_tokens = revised.text.split()
    matcher = difflib.SequenceMatcher(a=previous_tokens, b=revised_tokens)
    if previous_tokens != revised_tokens and matcher.ratio() < 0.45:
        previous_quote = previous.text.strip()
        revised_quote = revised.text.strip()
        return {
            "section_id": revised.section_id,
            "heading": revised.heading,
            "status": "modified",
            "previous_html": _windowed(previous_tokens, ["del"] * len(previous_tokens)),
            "revised_html": _windowed(revised_tokens, ["add"] * len(revised_tokens)),
            "changes": [
                _change(
                    revised,
                    "modification",
                    (
                        f"Section {revised.section_id} is rewritten. "
                        f'The previous text includes "{_clip(previous_quote, 120)}". '
                        f'The revised text includes "{_clip(revised_quote, 120)}".'
                    ),
                    previous_quote,
                    revised_quote,
                    True,
                )
            ],
        }
    previous_kinds = ["same"] * len(previous_tokens)
    revised_kinds = ["same"] * len(revised_tokens)
    changes: list[dict] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            quote = _display(previous_tokens[i1:i2])
            for index in range(i1, i2):
                previous_kinds[index] = "del"
            changes.append(
                _change(
                    revised,
                    "deletion",
                    f'Section {revised.section_id} removes "{_clip(quote)}".',
                    quote,
                    "",
                    _norm(quote) != "",
                )
            )
        elif tag == "insert":
            quote = _display(revised_tokens[j1:j2])
            for index in range(j1, j2):
                revised_kinds[index] = "add"
            changes.append(
                _change(
                    revised,
                    "addition",
                    f'Section {revised.section_id} adds "{_clip(quote)}".',
                    "",
                    quote,
                    _norm(quote) != "",
                )
            )
        else:
            previous_quote = _display(previous_tokens[i1:i2])
            revised_quote = _display(revised_tokens[j1:j2])
            for index in range(i1, i2):
                previous_kinds[index] = "del"
            for index in range(j1, j2):
                revised_kinds[index] = "add"
            substantive = _norm(previous_quote) != _norm(revised_quote)
            added_tail = _tail(previous_quote, revised_quote)
            removed_tail = _tail(revised_quote, previous_quote)
            if added_tail:
                summary = (
                    f'Section {revised.section_id} adds "{added_tail}" '
                    f'to the existing wording "{_clip(previous_quote, 80)}".'
                )
            elif removed_tail:
                summary = (
                    f'Section {revised.section_id} removes "{removed_tail}" '
                    f'from the wording "{_clip(revised_quote, 80)}".'
                )
            elif len(previous_tokens[i1:i2]) > 12 or len(revised_tokens[j1:j2]) > 12:
                summary = (
                    f"Section {revised.section_id} revises a passage. "
                    f'Previous wording includes "{_clip(previous_quote, 90)}". '
                    f'Revised wording includes "{_clip(revised_quote, 90)}".'
                )
            else:
                summary = f'Section {revised.section_id} changes "{previous_quote}" to "{revised_quote}".'
            changes.append(
                _change(revised, "modification", summary, previous_quote, revised_quote, substantive)
            )

    status = "modified" if any(item["substantive"] for item in changes) else "unchanged"
    return {
        "section_id": revised.section_id,
        "heading": revised.heading,
        "status": status,
        "previous_html": _windowed(previous_tokens, previous_kinds),
        "revised_html": _windowed(revised_tokens, revised_kinds),
        "changes": changes,
    }


def _whole(section: Section, status: str) -> dict:
    sentence = re.split(r"(?<=[.!?])\s+", section.text.strip())[0]
    if status == "added":
        change = _change(
            section,
            "addition",
            f"Section {section.section_id} ({section.heading}) is added in the revised version.",
            "",
            section.text.strip(),
            True,
        )
        return {
            "section_id": section.section_id,
            "heading": section.heading,
            "status": "added",
            "previous_html": _missing("previous"),
            "revised_html": _windowed(section.text.split(), ["add"] * len(section.text.split())),
            "changes": [change],
        }
    change = _change(
        section,
        "deletion",
        f"Section {section.section_id} ({section.heading}) is removed in the revised version.",
        section.text.strip(),
        "",
        True,
    )
    return {
        "section_id": section.section_id,
        "heading": section.heading,
        "status": "deleted",
        "previous_html": _windowed(section.text.split(), ["del"] * len(section.text.split())),
        "revised_html": _missing("revised"),
        "changes": [change],
    }


def compare_documents(previous: Document, revised: Document) -> dict:
    previous_map = {section.section_id: section for section in previous.sections}
    revised_map = {section.section_id: section for section in revised.sections}
    identifiers = sorted(set(previous_map) | set(revised_map), key=section_sort_key)
    sections = []
    for section_id in identifiers:
        old = previous_map.get(section_id)
        new = revised_map.get(section_id)
        if old and new:
            sections.append(_diff_pair(old, new))
        elif new:
            sections.append(_whole(new, "added"))
        else:
            sections.append(_whole(old, "deleted"))

    substantive = [
        change
        for section in sections
        for change in section["changes"]
        if change["substantive"]
    ]
    return {
        "sections": sections,
        "substantive_changes": substantive,
        "unchanged_count": sum(1 for section in sections if section["status"] == "unchanged"),
        "mode": "deterministic",
    }


def apply_explanations(comparison: dict, model_payload: dict | None) -> dict:
    """Replace diff sentences only when the model echoes the exact hunk quotes."""
    if not model_payload or not isinstance(model_payload.get("changes"), list):
        return comparison
    incoming = model_payload["changes"]
    used: set[int] = set()
    applied = 0
    for hunk_index, change in enumerate(comparison["substantive_changes"]):
        match_index = _match_change(change, incoming, used, hunk_index)
        if match_index is None:
            continue
        item = incoming[match_index]
        summary = " ".join(str(item.get("summary", "")).split())
        if not summary or len(summary) > 400 or change["section_id"] not in summary:
            continue
        if re.search(r"\benacted\b", summary, re.I):
            continue
        used.add(match_index)
        change["summary"] = summary
        change["source"] = "llm"
        applied += 1
    if applied:
        comparison["mode"] = "llm"
    return comparison


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _match_change(change: dict, incoming: list[dict], used: set[int], hunk_index: int) -> int | None:
    for index, item in enumerate(incoming):
        if index in used or not isinstance(item, dict):
            continue
        if str(item.get("section_id", "")).strip() != change["section_id"]:
            continue
        if str(item.get("type", "")).strip() != change["type"]:
            continue
        previous_quote = str(item.get("previous_quote", "")).strip()
        revised_quote = str(item.get("revised_quote", "")).strip()
        if previous_quote or revised_quote:
            previous_ok = _norm_ws(previous_quote) == _norm_ws(change["previous_quote"])
            revised_ok = _norm_ws(revised_quote) == _norm_ws(change["revised_quote"])
            if change["type"] == "addition" and revised_ok:
                return index
            if change["type"] == "deletion" and previous_ok:
                return index
            if change["type"] == "modification" and previous_ok and revised_ok:
                return index
            continue
        try:
            returned_index = int(item.get("hunk_index"))
        except (TypeError, ValueError):
            continue
        if returned_index == hunk_index:
            return index
    return None
