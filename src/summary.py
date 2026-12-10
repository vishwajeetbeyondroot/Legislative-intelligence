import re

from src.models import Document, Section

SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
PROVISION_RE = re.compile(
    r"\b(shall|must|may not|authorized to be appropriated|is amended|are amended)\b",
    re.I,
)
OBLIGATION_RE = re.compile(r"\b(shall|must)\b", re.I)
DATE_RE = re.compile(
    r"\b(\d+\s+(?:days|months|years)|fiscal year\s+\d{4}|"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})\b",
    re.I,
)
PURPOSE_RE = re.compile(r"purpose|findings", re.I)


def sentences(text: str) -> list[str]:
    protected = text
    for token in ("U.S.C.", "U.S.", "Sec.", "secs."):
        protected = protected.replace(token, token.replace(".", "\u0001"))
    return [
        part.replace("\u0001", ".").strip()
        for part in SENTENCE_RE.split(protected.strip())
        if part.strip()
    ]


def _point(section: Section, sentence: str) -> dict:
    return {
        "text": sentence,
        "section_id": section.section_id,
        "heading": section.heading,
        "quote": sentence,
    }


def _unique(items: list[dict], limit: int) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    kept: list[dict] = []
    for item in items:
        key = (item["section_id"], item["quote"])
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
        if len(kept) >= limit:
            break
    return kept


def build_summary(document: Document) -> dict:
    objectives: list[dict] = []
    provisions: list[dict] = []
    dates: list[dict] = []
    obligations: list[dict] = []
    for section in document.sections:
        for sentence in sentences(section.text):
            point = _point(section, sentence)
            if PURPOSE_RE.search(section.heading) or sentence.lower().startswith("the purpose"):
                objectives.append(point)
            if PROVISION_RE.search(sentence) and "short title" not in section.heading.lower():
                provisions.append(point)
            if DATE_RE.search(sentence):
                dates.append(point)
            if OBLIGATION_RE.search(sentence):
                obligations.append(point)

    purpose_line = next(
        (item for item in objectives if item["text"].lower().startswith("the purpose")),
        objectives[0] if objectives else None,
    )
    overview_parts = []
    if purpose_line:
        overview_parts.append(purpose_line["text"])
    if provisions:
        overview_parts.append(provisions[0]["text"])
    return {
        "overview": " ".join(overview_parts),
        "objectives": _unique(objectives, 5),
        "provisions": _unique(provisions, 6),
        "dates": _unique(dates, 6),
        "obligations": _unique(obligations, 6),
        "mode": "deterministic",
        "version": document.version,
        "version_label": document.version_label,
        "published": document.published,
        "title": document.title,
    }


def _contains(text: str, quote: str) -> bool:
    if not quote:
        return False
    folded_text = re.sub(r"\s+", " ", text).strip()
    folded_quote = re.sub(r"\s+", " ", quote).strip()
    return folded_quote in folded_text


def _corpus(document: Document) -> str:
    return "\n".join(section.text for section in document.sections)


def apply_summary(document: Document, model_payload: dict | None, fallback: dict) -> dict:
    if not model_payload or not isinstance(model_payload, dict):
        return fallback
    by_id = {section.section_id: section for section in document.sections}
    cleaned = {
        "overview": " ".join(str(model_payload.get("overview", "")).split()),
        "objectives": _validated_points(model_payload.get("objectives"), by_id),
        "provisions": _validated_points(model_payload.get("provisions"), by_id),
        "dates": _validated_points(model_payload.get("dates"), by_id),
        "obligations": _validated_points(model_payload.get("obligations"), by_id),
    }
    if len(cleaned["objectives"]) < 1 or len(cleaned["provisions"]) < 1:
        return fallback
    corpus = _corpus(document)
    overview = cleaned["overview"]
    if not overview or _unsupported(overview, corpus):
        overview = fallback["overview"]
    return {
        **fallback,
        "overview": overview,
        "objectives": cleaned["objectives"][:5],
        "provisions": cleaned["provisions"][:6],
        "dates": cleaned["dates"][:6] or fallback["dates"],
        "obligations": cleaned["obligations"][:6] or fallback["obligations"],
        "mode": "llm",
    }


def _validated_points(raw, by_id: dict[str, Section]) -> list[dict]:
    if not isinstance(raw, list):
        return []
    points = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        section_id = str(item.get("section_id", "")).strip()
        quote = str(item.get("quote", "")).strip()
        text = " ".join(str(item.get("text", "")).split())
        section = by_id.get(section_id)
        if section is None or not text or not _contains(section.text, quote):
            continue
        if re.search(r"\benacted\b", text, re.I):
            continue
        points.append(
            {"text": text, "section_id": section_id, "heading": section.heading, "quote": quote}
        )
    return points


def _unsupported(overview: str, corpus: str) -> bool:
    for amount in re.findall(r"\$[\d,]+", overview):
        if amount not in corpus:
            return True
    corpus_lower = corpus.lower()
    for word in ("quarterly", "annually", "monthly", "weekly"):
        if word in overview.lower() and word not in corpus_lower:
            return True
    return False
