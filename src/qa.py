import re

from src.models import Document, Section
from src.summary import sentences

STOP = {
    "the", "a", "an", "of", "to", "in", "for", "and", "or", "on", "by", "each",
    "who", "what", "when", "where", "how", "must", "shall", "is", "are", "was",
    "were", "this", "that", "with", "from", "as", "at", "it", "its", "be", "into",
    "over", "after", "before", "about", "not", "no", "does", "do", "did", "can",
    "could", "should", "would", "will", "than", "then", "there", "their", "has",
    "have", "had", "which", "under", "within", "only", "any", "all",
}
CUES = {
    "often": ["frequency", "quarterly", "annually", "monthly", "weekly"],
    "frequency": ["quarterly", "annually", "monthly", "weekly"],
    "when": ["effective", "date", "deadline", "months", "days"],
    "penalty": ["penalty", "fine", "sanction"],
    "criminal": ["penalty", "fine", "imprison"],
    "fund": ["appropriated", "grant", "fiscal"],
    "funding": ["appropriated", "grant", "fiscal"],
    "pay": ["payment", "invoice", "interest"],
    "payment": ["invoice", "interest", "deadline"],
    "publish": ["publication", "librarian", "xml"],
}
CHANGE_CUES = (
    "what changed",
    "what has changed",
    "what's changed",
    "what is different",
    "what was added",
    "what was deleted",
    "what was removed",
    "what was modified",
    "show the difference",
    "compare the versions",
    "compare these versions",
)
INSUFFICIENT = (
    "The loaded text does not contain enough evidence to answer that question. "
    "No source section is shown because none supports an answer."
)


def is_change_question(question: str) -> bool:
    folded = " ".join(question.lower().split())
    return any(cue in folded for cue in CHANGE_CUES)


def _tokens(text: str) -> list[str]:
    return [token for token in re.findall(r"[a-z0-9]+", text.lower()) if token not in STOP and len(token) > 2]


def _expand(question: str) -> list[str]:
    terms = _tokens(question)
    extra: list[str] = []
    for term in terms:
        extra.extend(CUES.get(term, []))
    return terms + extra


def _soft(left: str, right: str) -> bool:
    if left == right:
        return True
    if len(left) >= 5 and len(right) >= 5 and (left.startswith(right) or right.startswith(left)):
        return True
    return False


def _overlap(query_terms: list[str], text: str) -> list[str]:
    haystack = _tokens(text)
    found = []
    for term in query_terms:
        if any(_soft(term, candidate) for candidate in haystack):
            found.append(term)
    return found


def retrieve(question: str, sections: list[Section], limit: int = 4) -> list[dict]:
    query = _expand(question)
    if not query:
        return []
    ranked = []
    for section in sections:
        heading_hits = _overlap(query, section.heading)
        body_hits = _overlap(query, section.text)
        hits = list(dict.fromkeys(heading_hits + body_hits))
        if not hits:
            continue
        score = (len(hits) + len(heading_hits)) / len(set(query))
        ranked.append({"score": score, "hits": len(hits), "section": section})
    ranked.sort(key=lambda item: (item["score"], item["hits"]), reverse=True)
    return ranked[:limit]


def _supported(top: list[dict]) -> bool:
    if not top:
        return False
    best = top[0]
    long_hit = best["hits"] >= 1 and best["score"] >= 0.45 and _has_long_term(best)
    return best["hits"] >= 2 or long_hit


def _has_long_term(item: dict) -> bool:
    section: Section = item["section"]
    return any(len(token) >= 6 for token in _tokens(section.heading + " " + section.text))


def _best_sentence(question: str, section: Section) -> str:
    query = _expand(question)
    best = ""
    best_count = -1
    for sentence in sentences(section.text):
        count = len(set(_overlap(query, sentence)))
        if count > best_count:
            best = sentence.strip()
            best_count = count
    return best or section.text.strip()


def _insufficient() -> dict:
    return {
        "answer": INSUFFICIENT,
        "citations": [],
        "insufficient_evidence": True,
        "mode": "retrieval",
    }


def answer_question(
    question: str,
    document: Document,
    comparison: dict | None = None,
    model_payload: dict | None = None,
    retrieved: list[dict] | None = None,
) -> dict:
    cleaned = " ".join(question.split())
    if not cleaned:
        return _insufficient()
    if is_change_question(cleaned):
        return _answer_changes(comparison, document)

    found = retrieved if retrieved is not None else retrieve(cleaned, document.sections)
    if not _supported(found):
        return _insufficient()

    if model_payload is not None:
        checked = _from_model(model_payload, found, document)
        if checked is not None:
            return checked

    section: Section = found[0]["section"]
    sentence = _best_sentence(cleaned, section)
    return {
        "answer": f"Section {section.section_id} ({section.heading}): {sentence}",
        "citations": [_citation(document, section, sentence)],
        "insufficient_evidence": False,
        "mode": "retrieval",
        "retrieved_ids": [item["section"].section_id for item in found],
    }


def _answer_changes(comparison: dict | None, document: Document) -> dict:
    if not comparison:
        return {
            "answer": "Select two different versions before asking what changed.",
            "citations": [],
            "insufficient_evidence": True,
            "mode": "diff",
        }
    changes = comparison.get("substantive_changes") or []
    if not changes:
        return {
            "answer": "These two versions have no substantive text changes.",
            "citations": [],
            "insufficient_evidence": False,
            "mode": "diff",
        }
    citations = []
    seen: set[str] = set()
    for change in changes:
        section_id = change["section_id"]
        if section_id in seen:
            continue
        seen.add(section_id)
        quote = change.get("revised_quote") or change.get("previous_quote") or ""
        section = document.section(section_id)
        citations.append(
            {
                "section_id": section_id,
                "heading": change.get("heading") or (section.heading if section else ""),
                "quote": quote,
                "version": document.version,
                "version_label": document.version_label,
                "source_url": document.source_url,
            }
        )
    return {
        "answer": " ".join(change["summary"] for change in changes),
        "citations": citations,
        "insufficient_evidence": False,
        "mode": comparison.get("mode", "diff"),
    }


def _citation(document: Document, section: Section, quote: str) -> dict:
    return {
        "section_id": section.section_id,
        "heading": section.heading,
        "quote": quote,
        "version": document.version,
        "version_label": document.version_label,
        "source_url": document.source_url,
    }


def _from_model(payload: dict, found: list[dict], document: Document) -> dict | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("insufficient_evidence") is True:
        return _insufficient() | {"mode": "llm"}
    section_id = str(payload.get("section_id", "")).strip()
    quote = str(payload.get("quote", "")).strip()
    answer = " ".join(str(payload.get("answer", "")).split())
    allowed = {item["section"].section_id: item["section"] for item in found}
    section = allowed.get(section_id)
    if section is None or not answer or not quote:
        return None
    folded_section = re.sub(r"\s+", " ", section.text)
    folded_quote = re.sub(r"\s+", " ", quote)
    if folded_quote not in folded_section:
        return None
    if folded_quote not in re.sub(r"\s+", " ", answer):
        answer = f"{answer} {quote}"
    return {
        "answer": answer,
        "citations": [_citation(document, section, quote)],
        "insufficient_evidence": False,
        "mode": "llm",
        "retrieved_ids": list(allowed),
    }
