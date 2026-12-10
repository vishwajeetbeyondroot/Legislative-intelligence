import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src import store
from src.compare import apply_explanations, compare_documents
from src.context import build_context_pack
from src.impact import build_impact
from src.llm import complete_json, configured, model_name, request_json
from src.models import Document
from src.prompts import COMPARISON_SYSTEM, QA_SYSTEM, SUMMARY_SYSTEM
from src.qa import answer_question, is_change_question, retrieve
from src.summary import apply_summary, build_summary

CACHE_VERSION = "5"
VIEW_VERSION = "6"
ROOT = Path(__file__).resolve().parents[1]
BILLS = ROOT / "data" / "bills"
DB_PATH = ROOT / "data" / "legislative.db"


def startup(connection=None, folder=None) -> tuple[object, list[str]]:
    connection = connection or store.connect(DB_PATH)
    store.init(connection)
    if store.get_cache(connection, "meta:cache_version") != CACHE_VERSION:
        connection.execute("DELETE FROM cache")
        connection.commit()
        store.set_cache(connection, "meta:cache_version", CACHE_VERSION)
    errors = store.sync(connection, folder or BILLS)
    for document in store.all_documents(connection):
        key = f"summary:{document.doc_id}:deterministic"
        if store.get_cache(connection, key) is None:
            store.set_cache(connection, key, build_summary(document))
    return connection, errors


def view(connection, bill_id: str, previous_version: str, revised_version: str, use_llm: bool) -> dict:
    previous = store.get_document(connection, bill_id, previous_version)
    revised = store.get_document(connection, bill_id, revised_version)
    if previous is None or revised is None:
        raise KeyError("Selected version is not loaded")
    mode = "llm" if use_llm and configured() else "deterministic"
    cache_key = (
        f"view:{VIEW_VERSION}:{previous.doc_id}:{revised.doc_id}:{mode}:"
        f"{model_name() if mode == 'llm' else 'text'}"
    )
    cached = store.get_cache(connection, cache_key)
    if cached:
        return cached

    summary = build_summary(revised)
    comparison = compare_documents(previous, revised)
    impact = build_impact(revised)
    warning = ""
    if mode == "llm":
        summary, comparison, impact, warning = _enrich(previous, revised, summary, comparison, impact)
    payload = {
        "bill_id": bill_id,
        "title": revised.title,
        "previous": _public(previous),
        "revised": _public(revised),
        "summary": summary,
        "comparison": comparison,
        "impact": impact,
        "warning": warning,
        "cache_key": cache_key,
    }
    # Keep a failed model call, including its warning, so the next rerun does not
    # repeat the same request. The Retry button clears this entry.
    store.set_cache(connection, cache_key, payload)
    return payload


def ask(connection, bill_id: str, version: str, question: str, comparison: dict | None, use_llm: bool) -> dict:
    document = store.get_document(connection, bill_id, version)
    if document is None:
        raise KeyError("Selected version is not loaded")
    mode = "llm" if use_llm and configured() and not is_change_question(question) else "text"
    digest = hashlib.sha256(
        json.dumps(
            {
                "q": " ".join(question.split()),
                "doc": document.doc_id,
                "mode": mode,
                "model": model_name() if mode == "llm" else "text",
                "changes": [item["summary"] for item in (comparison or {}).get("substantive_changes", [])],
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    cache_key = f"qa:{digest}"
    cached = store.get_cache(connection, cache_key)
    if cached:
        return cached

    found = retrieve(question, document.sections)
    model_payload = None
    if mode == "llm" and found:
        sections = [
            {
                "section_id": item["section"].section_id,
                "heading": item["section"].heading,
                "text": item["section"].text[:4000],
            }
            for item in found
        ]
        model_payload = complete_json(
            QA_SYSTEM,
            json.dumps({"question": question, "sections": sections}),
        )
    result = answer_question(question, document, comparison, model_payload, found)
    store.set_cache(connection, cache_key, result)
    return result


def search_workspace(connection, query: str, limit: int = 12) -> list[dict]:
    """Search every loaded document and return section-level navigation targets."""
    cleaned = " ".join(query.split())
    if len(cleaned) < 2:
        return []
    folded = cleaned.casefold()
    results = []
    for document in store.all_documents(connection):
        title_match = folded in document.title.casefold() or folded in document.bill_id.casefold()
        found = retrieve(cleaned, document.sections, limit=3)
        if title_match and not found and document.sections:
            found = [{"score": 1.0, "hits": 1, "section": document.sections[0]}]
        for item in found:
            section = item["section"]
            text = " ".join(section.text.split())
            position = text.casefold().find(folded)
            start = max(0, position - 90) if position >= 0 else 0
            snippet = text[start : start + 260]
            if start:
                snippet = "…" + snippet
            if start + 260 < len(text):
                snippet += "…"
            results.append(
                {
                    "bill_id": document.bill_id,
                    "version": document.version,
                    "version_label": document.version_label,
                    "title": document.title,
                    "section_id": section.section_id,
                    "heading": section.heading,
                    "snippet": snippet,
                    "score": float(item["score"]) + (1.0 if title_match else 0.0),
                    "hits": int(item.get("hits", 0)),
                }
            )
    results.sort(key=lambda item: (item["score"], item["hits"]), reverse=True)
    return results[:limit]


def context_for_analysis(analysis: dict, max_chars: int = 24000) -> str:
    return build_context_pack(analysis, max_chars=max_chars)


def ingest_public_bill(
    connection,
    congress: int,
    kind: str,
    number: int,
    versions: list[str] | None = None,
    require_comparison: bool = False,
    documents: list[Document] | None = None,
) -> tuple[str, list[str]]:
    from src.govinfo import fetch_bill, render_store_text

    if documents is None:
        documents, notes = fetch_bill(congress, kind, number, extra_versions=versions)
    else:
        notes = []
    if not documents:
        detail = " ".join(notes) or "GovInfo returned no bill text."
        raise ValueError(detail)
    if require_comparison and len({document.version for document in documents}) < 2:
        raise ValueError(
            "GovInfo returned only one readable version of this bill. "
            "There is no earlier text to compare; choose another revised bill or retry later."
        )
    if require_comparison:
        ordered = sorted(documents, key=lambda document: (document.published, document.version))
        if not any(
            compare_documents(ordered[index], ordered[index + 1])["substantive_changes"]
            for index in range(len(ordered) - 1)
        ):
            raise ValueError(
                "GovInfo has multiple versions of this bill, but their text has no substantive changes. "
                "Choose another bill to compare."
            )
    BILLS.mkdir(parents=True, exist_ok=True)
    bill_id = documents[0].bill_id
    keep = {f"{document.bill_id}-{document.version}.txt" for document in documents}
    for path in BILLS.glob(f"{bill_id}-*.txt"):
        if path.name not in keep:
            path.unlink()
    for document in documents:
        path = BILLS / f"{document.bill_id}-{document.version}.txt"
        path.write_text(render_store_text(document), encoding="utf-8")
    startup(connection)
    return documents[0].bill_id, notes


def save_upload(payload: bytes, filename: str) -> str:
    from src.preprocess import preprocess, store_text

    document = preprocess(payload, filename)
    BILLS.mkdir(parents=True, exist_ok=True)
    path = BILLS / f"{document.bill_id}-{document.version}.txt"
    path.write_text(store_text(document), encoding="utf-8")
    return document.bill_id


def _enrich(previous: Document, revised: Document, summary: dict, comparison: dict, impact: dict):
    warnings = []
    priority_ids = _referenced_section_ids(summary, impact, comparison)
    section_payload = _bounded_sections(revised, priority_ids)
    hunks = _bounded_hunks(comparison["substantive_changes"])
    summary_request = (
        SUMMARY_SYSTEM,
        json.dumps({"title": revised.title, "version": revised.version_label, "sections": section_payload}),
        1100,
    )
    comparison_request = None
    if hunks:
        comparison_request = (
            COMPARISON_SYSTEM,
            json.dumps(
                {
                    "bill_id": revised.bill_id,
                    "previous_version": previous.version_label,
                    "revised_version": revised.version_label,
                    "hunks": hunks,
                }
            ),
            1000,
        )

    # Summary and comparison are independent. One round trip instead of two
    # keeps the page from waiting out a second long completion.
    with ThreadPoolExecutor(max_workers=2) as pool:
        summary_future = pool.submit(request_json, *summary_request)
        comparison_future = pool.submit(request_json, *comparison_request) if comparison_request else None
        summary_payload, summary_error = summary_future.result()
        if comparison_future is not None:
            comparison_payload, comparison_error = comparison_future.result()
        else:
            comparison_payload, comparison_error = None, ""

    if summary_error:
        warnings.append(summary_error)
    summary = apply_summary(revised, summary_payload, summary)
    if comparison_request is not None:
        if comparison_error:
            warnings.append(comparison_error)
        comparison = apply_explanations(comparison, comparison_payload)

    # The deterministic impact already cites source text. A third model request
    # is omitted so enrichment stays one parallel round trip.
    unique = []
    for note in warnings:
        if note not in unique:
            unique.append(note)
    return summary, comparison, impact, " ".join(unique)


def _referenced_section_ids(summary: dict, impact: dict, comparison: dict) -> list[str]:
    found = []
    for key in ("objectives", "provisions", "dates", "obligations"):
        for item in summary.get(key) or []:
            section_id = str(item.get("section_id", ""))
            if section_id and section_id not in found:
                found.append(section_id)
    for item in impact.get("items") or []:
        section_id = str(item.get("section_id", ""))
        if section_id and section_id not in found:
            found.append(section_id)
    for item in comparison.get("substantive_changes") or []:
        section_id = str(item.get("section_id", ""))
        if section_id and section_id not in found:
            found.append(section_id)
    return found


def _bounded_sections(
    document: Document,
    priority_ids: list[str] | None = None,
    max_chars: int = 8000,
    max_sections: int = 12,
) -> list[dict]:
    """Select representative source sections without exceeding model request limits."""
    by_id = {section.section_id: section for section in document.sections}
    ordered = []
    for section_id in priority_ids or []:
        section = by_id.get(section_id)
        if section is not None and section not in ordered:
            ordered.append(section)
    for section in document.sections[:12]:
        if section not in ordered:
            ordered.append(section)
    if len(document.sections) > 12:
        step = max(1, len(document.sections) // 12)
        for section in document.sections[::step]:
            if section not in ordered:
                ordered.append(section)

    payload = []
    used = 0
    for section in ordered:
        if len(payload) >= max_sections or used >= max_chars:
            break
        overhead = len(section.section_id) + len(section.heading) + 80
        available = max_chars - used - overhead
        if available < 240:
            break
        text = section.text[: min(1400, available)]
        payload.append({"section_id": section.section_id, "heading": section.heading, "text": text})
        used += overhead + len(text)
    return payload


def _bounded_hunks(changes: list[dict], max_chars: int = 6000, max_hunks: int = 8) -> list[dict]:
    payload = []
    used = 0
    for index, change in enumerate(changes):
        item = {
            "hunk_index": index,
            "section_id": change["section_id"],
            "heading": change["heading"],
            "type": change["type"],
            "previous_quote": change["previous_quote"][:280],
            "revised_quote": change["revised_quote"][:280],
        }
        size = len(json.dumps(item))
        if len(payload) >= max_hunks or used + size > max_chars:
            break
        payload.append(item)
        used += size
    return payload


def _public(document: Document) -> dict:
    return {
        "doc_id": document.doc_id,
        "bill_id": document.bill_id,
        "title": document.title,
        "version": document.version,
        "version_label": document.version_label,
        "jurisdiction": document.jurisdiction,
        "published": document.published,
        "source_url": document.source_url,
        "status": document.status,
        "sample": document.sample,
        "notice": document.notice,
        "sections": [
            {
                "section_id": section.section_id,
                "heading": section.heading,
                "text": section.text,
                "position": section.position,
            }
            for section in document.sections
        ],
    }
