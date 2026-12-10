import re

from src.models import Document
from src.summary import OBLIGATION_RE, sentences

RULES = (
    (
        "Federal agencies",
        re.compile(r"\b(agency|agencies|Director|Administrator|Librarian)\b"),
        "The revised text assigns a duty to a government office named in the cited section.",
        True,
    ),
    (
        "Small-business contractors",
        re.compile(r"small-business|small business", re.I),
        "The revised text sets a payment or contracting condition for a small-business contractor.",
        True,
    ),
    (
        "Public water systems",
        re.compile(r"drinking water|public water system", re.I),
        "The revised text concerns funding or eligibility for a public water system.",
        True,
    ),
    (
        "Reporting entities",
        re.compile(r"\b(report|reports|reporting)\b", re.I),
        "The revised text creates or changes a reporting duty.",
        True,
    ),
    (
        "Funding",
        re.compile(r"\b(appropriat\w*|grant|grants|fiscal year)\b", re.I),
        "The revised text names a grant, an appropriation, or a fiscal year.",
        False,
    ),
)


def build_impact(document: Document) -> dict:
    items = []
    seen = set()
    for label, pattern, implication, require_duty in RULES:
        if label in seen:
            continue
        for section in document.sections:
            if "short title" in section.heading.lower():
                continue
            quote = next(
                (
                    sentence
                    for sentence in sentences(section.text)
                    if pattern.search(sentence) and (not require_duty or OBLIGATION_RE.search(sentence))
                ),
                "",
            )
            if not quote:
                continue
            items.append(
                {
                    "stakeholder": label,
                    "implication": implication,
                    "section_id": section.section_id,
                    "heading": section.heading,
                    "quote": quote,
                }
            )
            seen.add(label)
            break
    return {
        "items": items[:4],
        "disclaimer": "Inference from the revised text. This is not legal advice and not a statement of enacted law.",
        "mode": "deterministic",
    }


def apply_impact(document: Document, model_payload: dict | None, fallback: dict) -> dict:
    if not model_payload or not isinstance(model_payload.get("items"), list):
        return fallback
    by_id = {section.section_id: section for section in document.sections}
    items = []
    for raw in model_payload["items"]:
        if not isinstance(raw, dict):
            continue
        section = by_id.get(str(raw.get("section_id", "")).strip())
        quote = str(raw.get("quote", "")).strip()
        stakeholder = " ".join(str(raw.get("stakeholder", "")).split())
        implication = " ".join(str(raw.get("implication", "")).split())
        if section is None or not stakeholder or not implication or quote not in section.text:
            continue
        if re.search(r"\benacted\b|\blegal advice\b", implication, re.I):
            continue
        items.append(
            {
                "stakeholder": stakeholder,
                "implication": implication,
                "section_id": section.section_id,
                "heading": section.heading,
                "quote": quote,
            }
        )
    if not items:
        return fallback
    return {**fallback, "items": items[:4], "mode": "llm"}
