import html
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import streamlit as st

from src import pipeline, store
from src.compare import display_pair, revision_pair
from src.govinfo import fetch_bill
from src.llm import configured, model_name
from src.official import search_official_bills
from src.pdf import text_to_pdf
from src.report import build_report

st.set_page_config(
    page_title="Legislative Intelligence AI",
    page_icon="§",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .stApp { background: #071018; color: #e6eef8; }
    [data-testid="stHeader"] { background: transparent; }
    [data-testid="stAppViewContainer"], [data-testid="stMain"] {
        background:
            linear-gradient(rgba(255,255,255,0.03) 1px, transparent 1px),
            linear-gradient(90deg, rgba(255,255,255,0.03) 1px, transparent 1px),
            radial-gradient(ellipse 70% 46% at 0% -8%, rgba(43, 184, 176, 0.28), transparent 58%),
            radial-gradient(ellipse 55% 42% at 100% 0%, rgba(212, 175, 90, 0.22), transparent 52%),
            radial-gradient(ellipse 48% 40% at 78% 108%, rgba(37, 99, 235, 0.30), transparent 60%),
            linear-gradient(162deg, #061018 0%, #0b1c33 40%, #12304a 72%, #1a2438 100%);
        background-size: 46px 46px, 46px 46px, auto, auto, auto, auto;
        background-attachment: fixed;
        color: #e6eef8;
    }
    section[data-testid="stSidebar"] {
        background: linear-gradient(180deg, #0b1628 0%, #101e36 55%, #16263c 100%);
        border-right: 1px solid rgba(212, 175, 90, 0.28);
    }
    .block-container { padding-top: 1.5rem; max-width: 1180px; }
    h1, h2, h3 { letter-spacing: -0.02em; color: #f4f7fb; }
    .hero {
        position: relative; overflow: hidden; border-radius: 18px;
        padding: 1.35rem 1.45rem 1.15rem; margin: 0 0 0.85rem 0;
        background: linear-gradient(128deg, rgba(14, 36, 62, 0.92) 0%, rgba(16, 32, 54, 0.78) 48%, rgba(48, 38, 16, 0.72) 100%);
        border: 1px solid rgba(212, 175, 90, 0.42);
        box-shadow: 0 18px 48px rgba(0, 0, 0, 0.32), inset 0 1px 0 rgba(255,255,255,0.08);
    }
    .hero::after {
        content: ""; position: absolute; inset: 0; pointer-events: none;
        background: linear-gradient(115deg, transparent 18%, rgba(43, 184, 176, 0.16) 42%, transparent 58%, rgba(212, 175, 90, 0.18) 78%, transparent 92%);
    }
    .seal {
        position: relative; z-index: 1; display: inline-flex; align-items: center; justify-content: center;
        width: 2.4rem; height: 2.4rem; margin-bottom: 0.55rem; border-radius: 999px;
        color: #f6e7bf; font-family: Georgia, serif; font-size: 1.15rem;
        background: radial-gradient(circle at 35% 30%, #3a4e68, #142033 70%);
        border: 1px solid rgba(212, 175, 90, 0.7);
        box-shadow: 0 0 0 4px rgba(43, 184, 176, 0.12);
    }
    .kicker { position: relative; z-index: 1; letter-spacing: 0.16em; text-transform: uppercase;
              font-size: 0.74rem; color: #e4c56a; margin: 0 0 0.25rem 0; font-family: "Segoe UI", sans-serif; }
    .hero h1 { position: relative; z-index: 1; margin: 0 0 0.35rem 0; font-family: "Segoe UI", sans-serif;
               font-size: 2.15rem; font-weight: 650; color: #f7fbff; }
    .lede { position: relative; z-index: 1; margin: 0; color: #d5e2f2; font-family: "Segoe UI", sans-serif; }
    .banner { border: 1px solid rgba(43, 184, 176, 0.35);
              background: linear-gradient(90deg, rgba(43, 184, 176, 0.14), rgba(212, 175, 90, 0.14));
              color: #e7f2fb; padding: 0.75rem 0.95rem; border-radius: 12px; margin: 0 0 1rem 0;
              font-family: "Segoe UI", sans-serif; font-size: 0.95rem; }
    .panel-label { font-family: "Segoe UI", sans-serif; font-size: 0.78rem;
                   letter-spacing: 0.1em; text-transform: uppercase; color: #e4c56a; margin: 0; }
    .billtext { font-family: Georgia, "Times New Roman", serif; line-height: 1.55; color: #1c1915;
                background: linear-gradient(180deg, #fbf6ea, #f0e6d0); border: 1px solid rgba(212, 175, 90, 0.55);
                border-radius: 10px; padding: 0.8rem 0.9rem; min-height: 4.5rem;
                max-height: min(52vh, 520px); overflow-y: auto; overflow-x: hidden;
                scrollbar-gutter: stable; overflow-wrap: anywhere; }
    .billtext .del { background: #f6d0d0; text-decoration: line-through; }
    .billtext .add { background: #d5efdc; }
    .billtext .missing { color: #7a7166; font-style: italic; margin: 0; }
    .source { font-family: Georgia, "Times New Roman", serif; line-height: 1.55; color: #1c1915;
              background: linear-gradient(180deg, #fbf6ea, #f0e6d0); border-left: 3px solid #d4af5a;
              border-radius: 0 10px 10px 0; padding: 0.7rem 0.9rem;
              min-height: 8rem; max-height: min(62vh, 640px); overflow-y: auto; overflow-x: hidden;
              scrollbar-gutter: stable; overflow-wrap: anywhere; }
    .billtext::-webkit-scrollbar, .source::-webkit-scrollbar { width: 10px; }
    .billtext::-webkit-scrollbar-thumb, .source::-webkit-scrollbar-thumb {
        background: rgba(20, 56, 78, 0.48); border-radius: 999px; border: 2px solid #f0e6d0;
    }
    mark { background: #f3e2a7; }
    .gap { background: rgba(212, 175, 90, 0.12); border: 1px solid rgba(212, 175, 90, 0.45);
           color: #f6e7bf; border-radius: 12px; padding: 0.8rem 1rem; }
    div[data-testid="stMetric"] {
        background: linear-gradient(160deg, rgba(18, 42, 68, 0.92), rgba(12, 24, 42, 0.78));
        border: 1px solid rgba(43, 184, 176, 0.32); border-radius: 14px; padding: 0.45rem 0.7rem;
        box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
    }
    a { color: #7ee0d6; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def initialize_database() -> tuple[str, ...]:
    """Initialize seeded data once per app process instead of on every rerun."""
    initial = store.connect(pipeline.DB_PATH)
    try:
        _, errors = pipeline.startup(initial)
        return tuple(errors)
    finally:
        initial.close()


def connection():
    """Keep SQLite connections session-local; sharing one across threads is unsafe."""
    if "database_connection" not in st.session_state:
        st.session_state.database_connection = store.connect(pipeline.DB_PATH)
    return st.session_state.database_connection


def set_focus(section_id: str, quote: str, bill_id: str) -> None:
    st.session_state.focus_section = section_id
    st.session_state.focus_quote = quote
    st.session_state.focus_bill = bill_id


def mark_quote(text: str, quote: str) -> str:
    escaped = html.escape(text)
    needle = html.escape(quote or "")
    if needle and needle in escaped:
        escaped = escaped.replace(needle, f"<mark>{needle}</mark>", 1)
    return escaped.replace("\n", "<br>")


def section_body(document: dict, section_id: str):
    for section in document["sections"]:
        if section["section_id"] == section_id:
            return section
    return None


def changed_ids(analysis: dict) -> list[str]:
    found = []
    for change in analysis["comparison"]["substantive_changes"]:
        if change["section_id"] not in found:
            found.append(change["section_id"])
    return found


def render_source_button(label: str, section_id: str, quote: str, bill_id: str, key: str) -> None:
    st.button(label, key=key, on_click=set_focus, args=(section_id, quote, bill_id))


@st.cache_data(ttl=600, show_spinner=False)
def changed_bill_versions(congress: int, kind: str, number: int, versions: tuple[str, ...]):
    introduced = "is" if kind.startswith("s") else "ih"
    candidates = list(dict.fromkeys((introduced, *versions)))
    documents, notes = fetch_bill(congress, kind, number, only_versions=candidates)
    ordered = sorted(documents, key=lambda item: (item.published, item.version))
    pair = revision_pair(ordered)
    return (ordered, notes, pair) if pair else ([], notes, None)


def render_comparison_section(section: dict, bill_id: str, key_prefix: str) -> None:
    st.markdown(f"**Section {section['section_id']} · {section['heading']}** · {section['status']}")
    left, right = st.columns(2)
    with left:
        st.caption("Previous")
        st.markdown(f'<div class="billtext">{section["previous_html"]}</div>', unsafe_allow_html=True)
    with right:
        st.caption("Revised")
        st.markdown(f'<div class="billtext">{section["revised_html"]}</div>', unsafe_allow_html=True)
    for change in section["changes"]:
        if change["substantive"]:
            st.write(change["summary"])
    render_source_button(
        f"Source § {section['section_id']}",
        section["section_id"],
        "",
        bill_id,
        f"{key_prefix}-{section['section_id']}",
    )


def open_search_result(bill_id: str, version: str, section_id: str, quote: str) -> None:
    st.session_state.pending_bill = bill_id
    st.session_state.pending_version = version
    st.session_state.focus_section = section_id
    st.session_state.focus_quote = quote
    st.session_state.focus_bill = bill_id


def render_official_search(connection) -> None:
    with st.form("official-source-search"):
        search_col, congress_col, button_col = st.columns([4.5, 1.2, 1.2], vertical_alignment="bottom")
        with search_col:
            query = st.text_input(
                "Search official federal legislation",
                placeholder="Search GovInfo by topic, title, agency, or bill number",
            )
            revised_only = st.checkbox(
                "Only bills whose text was revised",
                value=True,
                help="Keeps a bill only when a later official version changes the wording. Republished or unchanged text is left out.",
            )
        with congress_col:
            congress = st.number_input(
                "Congress", min_value=103, max_value=119, value=119, step=1, key="official_congress"
            )
        with button_col:
            submitted = st.form_submit_button("Search", type="primary", use_container_width=True)
    if submitted:
        with st.spinner("Searching GovInfo and keeping bills whose text actually changed"):
            try:
                candidates = search_official_bills(
                    query, int(congress), revised_only=revised_only
                )
                if revised_only:
                    verified = []
                    failures: list[str] = []
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        jobs = {
                            pool.submit(
                                changed_bill_versions,
                                item["congress"], item["kind"], item["number"],
                                tuple(item["versions"]),
                            ): item
                            for item in candidates
                        }
                        for future in as_completed(jobs):
                            try:
                                documents, _notes, pair = future.result()
                            except Exception as exc:
                                failures.append(str(exc))
                                continue
                            if documents and pair:
                                item = jobs[future].copy()
                                item["_documents"] = documents
                                item["_pair"] = pair
                                item["versions"] = [document.version for document in documents]
                                verified.append(item)
                    candidate_order = {
                        (item["kind"], item["number"]): index
                        for index, item in enumerate(candidates)
                    }
                    verified.sort(key=lambda item: candidate_order[(item["kind"], item["number"])])
                    st.session_state.official_results = verified
                    st.session_state.official_filtered = bool(candidates) and not verified
                    st.session_state.official_error = "" if verified or not failures else failures[0]
                else:
                    st.session_state.official_results = candidates
                    st.session_state.official_filtered = False
                    st.session_state.official_error = ""
            except ValueError as exc:
                st.session_state.official_results = []
                st.session_state.official_error = str(exc)
    if st.session_state.get("official_error"):
        st.warning(st.session_state.official_error)
    results = st.session_state.get("official_results") or []
    if submitted and not results and not st.session_state.get("official_error"):
        if st.session_state.get("official_filtered"):
            st.info("GovInfo has matching bills, but none of them change the wording in a later version.")
        else:
            st.info("No official bill packages matched that search.")
    if not results:
        return
    with st.expander(f"Official search results ({len(results)})", expanded=True):
        for index, result in enumerate(results):
            versions = ", ".join(sorted(set(result["versions"])))
            result_text, result_action = st.columns([5, 1.5], vertical_alignment="center")
            with result_text:
                st.markdown(f"**{result['kind'].upper()} {result['number']} · {result['title']}**")
                st.caption(
                    f"Updated {result['last_modified'][:10] or 'date unavailable'} · "
                    f"Published versions: {versions or 'unknown'} · "
                    f"[GovInfo]({result['govinfo_url']}) · [Congress.gov]({result['congress_url']})"
                )
            with result_action:
                load = st.button("Load and compare", key=f"official-load-{index}", use_container_width=True)
            if load:
                with st.spinner("Loading official XML versions from GovInfo"):
                    try:
                        loaded_id, notes = pipeline.ingest_public_bill(
                            connection,
                            result["congress"],
                            result["kind"],
                            result["number"],
                            versions=result["versions"],
                            require_comparison=True,
                            documents=result.get("_documents"),
                        )
                    except Exception as exc:
                        st.error(str(exc))
                    else:
                        pair = result.get("_pair") or ("", "")
                        st.session_state.pending_bill = loaded_id
                        st.session_state.pending_version = ""
                        st.session_state.pending_prev = pair[0]
                        st.session_state.pending_rev = pair[1]
                        st.session_state.fetch_note = " ".join(notes)
                        st.rerun()


load_errors = initialize_database()
conn = connection()
bills = store.list_bills(conn)

st.markdown(
    """
    <div class="hero">
      <div class="seal">§</div>
      <p class="kicker">Legislative intelligence · December 2026</p>
      <h1>Legislative Intelligence AI</h1>
      <p class="lede">One workspace for a selected bill: the revised-version summary and the version difference stay on screen together.</p>
    </div>
    """,
    unsafe_allow_html=True,
)
render_official_search(conn)

if not bills:
    st.info("No bill is loaded yet. Fetch a public bill from GovInfo in the sidebar and the analysis will run on that text.")

document_count = sum(bill["version_count"] for bill in bills)
pair_count = sum(1 for bill in bills if bill["version_count"] >= 2)
metric_cols = st.columns(3)
metric_cols[0].metric("Documents", f"{document_count:02d}")
metric_cols[1].metric("Comparisons", f"{pair_count:02d}")
metric_cols[2].metric("Analyzed", f"{store.analyzed_count(conn):02d}")
st.caption("Comparisons counts bills that have two or more versions. Analyzed counts documents with a stored summary.")

for message in load_errors:
    st.warning(message)

use_model = configured()
with st.sidebar:
    st.header("Workspace")
    st.caption("GovInfo bills collection")
    st.markdown("[Public bill collection](https://www.govinfo.gov/app/collection/bills)")
    st.divider()
    st.subheader("Search the workspace")
    workspace_query = st.text_input(
        "Search all documents",
        placeholder="Search a duty, deadline, agency, or bill ID",
        label_visibility="collapsed",
    )
    if workspace_query.strip():
        workspace_results = pipeline.search_workspace(conn, workspace_query)
        if not workspace_results:
            st.caption("No matching section found.")
        for index, result in enumerate(workspace_results[:6]):
            st.markdown(f"**{result['title']}**")
            st.caption(
                f"{result['version_label']} · Section {result['section_id']} · {result['heading']}\n\n"
                f"{result['snippet']}"
            )
            st.button(
                "Open result",
                key=f"workspace-result-{index}",
                on_click=open_search_result,
                args=(result["bill_id"], result["version"], result["section_id"], workspace_query.strip()),
            )
    st.divider()
    with st.expander("Official data sources"):
        st.markdown("[GovInfo Congressional Bills](https://www.govinfo.gov/app/collection/bills)")
        st.markdown("[GovInfo Bulk Data](https://www.govinfo.gov/bulkdata)")
        st.markdown("[Congress.gov API](https://api.congress.gov/)")
        st.markdown("[GovInfo Developer Hub](https://www.govinfo.gov/developers)")
    st.divider()
    st.subheader("Analyze a public bill")
    st.caption("GovInfo is queried for every published version. The summary and comparison run on the text that comes back.")
    congress = st.number_input("Congress", min_value=103, max_value=119, value=119, step=1)
    kind = st.selectbox("Bill type", ["hr", "s"], format_func=lambda item: "H.R." if item == "hr" else "S.")
    number = st.number_input("Bill number", min_value=1, max_value=40000, value=2140, step=1)
    if st.button("Fetch and analyze", type="primary"):
        with st.spinner("Retrieving the published text from GovInfo"):
            try:
                loaded_id, notes = pipeline.ingest_public_bill(conn, int(congress), kind, int(number))
            except Exception as exc:
                st.error(str(exc))
            else:
                st.session_state.pending_bill = loaded_id
                st.session_state.fetch_note = " ".join(notes)
                st.rerun()
    with st.expander("Upload a document"):
        st.caption("PDF, Word, XML, HTML, or text. The file is preprocessed into sections, then summarized and compared.")
        upload = st.file_uploader(
            "Bill file",
            type=["pdf", "docx", "xml", "html", "htm", "txt", "md"],
            label_visibility="collapsed",
        )
        if upload is not None and st.button("Preprocess and analyze"):
            with st.spinner("Extracting text and building sections"):
                try:
                    loaded_id = pipeline.save_upload(upload.getvalue(), upload.name)
                    pipeline.startup(conn)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.pending_bill = loaded_id
                    st.session_state.prev_version = ""
                    st.session_state.rev_version = ""
                    st.rerun()

if not bills:
    st.stop()

fetch_note = st.session_state.pop("fetch_note", "")
if fetch_note and fetch_note.strip():
    st.caption(fetch_note)

bill_labels = {bill["bill_id"]: bill["title"] for bill in bills}
bill_ids = list(bill_labels)
pending = st.session_state.get("pending_bill")
if pending in bill_ids:
    st.session_state.bill_id = pending
    pending_version = st.session_state.pop("pending_version", "")
    st.session_state.prev_version = st.session_state.pop("pending_prev", "") or pending_version
    st.session_state.rev_version = st.session_state.pop("pending_rev", "") or pending_version
    st.session_state.pending_bill = ""
if st.session_state.get("bill_id") not in bill_ids:
    st.session_state.bill_id = "hr2001-119" if "hr2001-119" in bill_ids else bill_ids[0]

pick_cols = st.columns([1.4, 1, 1])
with pick_cols[0]:
    bill_id = st.selectbox("Bill", bill_ids, format_func=lambda item: bill_labels[item], key="bill_id")
versions = store.list_versions(conn, bill_id)
version_ids = [item["version"] for item in versions]
version_labels = {item["version"]: f"{item['version_label']} · {item['published']}" for item in versions}
if st.session_state.get("prev_version") not in version_ids:
    st.session_state.prev_version = version_ids[0]
if st.session_state.get("rev_version") not in version_ids:
    st.session_state.rev_version = version_ids[-1]
if st.session_state.get("pair_bill") != bill_id:
    loaded = [store.get_document(conn, bill_id, version) for version in version_ids]
    pair = display_pair([item for item in loaded if item is not None])
    if pair:
        st.session_state.prev_version = pair[0]
        st.session_state.rev_version = pair[1]
    st.session_state.pair_bill = bill_id
with pick_cols[1]:
    previous_version = st.selectbox(
        "Previous version", version_ids, format_func=lambda item: version_labels[item], key="prev_version"
    )
with pick_cols[2]:
    revised_version = st.selectbox(
        "Revised version", version_ids, format_func=lambda item: version_labels[item], key="rev_version"
    )

if st.button("Refresh this bill from GovInfo"):
    match = re.fullmatch(r"([a-z]+)(\d+)-(\d+)", bill_id)
    if not match:
        st.error("This bill id cannot be refreshed from GovInfo.")
    else:
        with st.spinner("Retrieving the latest published text and analyzing it"):
            try:
                pipeline.ingest_public_bill(conn, int(match.group(3)), match.group(1), int(match.group(2)))
            except Exception as exc:
                st.error(str(exc))
            else:
                st.rerun()

model_view_key = (bill_id, previous_version, revised_version, model_name()) if use_model else None
model_view = st.session_state.get("model_view")
if use_model and st.session_state.get("model_view_key") == model_view_key and model_view:
    analysis = model_view
else:
    # Render the grounded comparison immediately; enrich it after the page is visible.
    analysis = pipeline.view(conn, bill_id, previous_version, revised_version, False)

revised = analysis["revised"]
previous = analysis["previous"]
if analysis.get("warning"):
    st.warning(f"Model unavailable. Showing the text-based result. {analysis['warning']}")
    if st.button("Retry model"):
        store.delete_cache(conn, analysis["cache_key"])
        st.session_state.pop("model_view", None)
        st.session_state.pop("model_view_key", None)
        st.rerun()

st.markdown(f"### {revised['title']}")
st.caption(
    f"{revised['jurisdiction']} · {revised['status']} · Summary of {revised['version_label']} ({revised['published']})"
)
if previous_version == revised_version:
    st.info("Choose two different versions to compare. The summary still describes this version.")

ids = changed_ids(analysis)
st.markdown('<p class="panel-label">AI summary</p>', unsafe_allow_html=True)
st.markdown(analysis["summary"]["overview"])
if ids:
    joined = ", ".join(ids)
    st.markdown(f"**Changes in this pair:** sections {joined}.")
elif previous_version != revised_version:
    st.markdown("**Changes in this pair:** no substantive text changes.")
st.caption(f"Summary source: {'model, checked against the text' if analysis['summary']['mode'] == 'llm' else 'revised text'}.")

st.markdown('<p class="panel-label">Version comparison</p>', unsafe_allow_html=True)
st.caption(
    f"{previous['version_label']} ({previous['published']}) → {revised['version_label']} ({revised['published']})"
)
st.caption("Deletions are struck through. Additions are highlighted. Sections that only changed number stay unchanged.")
visible = [section for section in analysis["comparison"]["sections"] if section["status"] != "unchanged"]
unchanged = analysis["comparison"]["unchanged_count"]
st.caption(f"{unchanged} {'section' if unchanged == 1 else 'sections'} unchanged.")
if not visible:
    st.info("No substantive text changes between these versions.")
preview, rest = visible[:6], visible[6:]
for section in preview:
    render_comparison_section(section, bill_id, "cmp")
if rest:
    st.caption(f"{len(rest)} more changed sections are listed here. Open one to see its wording.")
    labels = [f"Section {section['section_id']} · {section['heading']}" for section in rest]
    choice = st.selectbox(
        "More changed sections",
        labels,
        index=None,
        placeholder="Open a changed section",
        key=f"more-changes-{bill_id}-{previous_version}-{revised_version}",
    )
    if choice:
        render_comparison_section(rest[labels.index(choice)], bill_id, "cmp-more")

summary_points, summary_details = st.columns([1.25, 1], gap="large")
with summary_points:
    for index, point in enumerate(analysis["summary"]["provisions"][:4]):
        st.markdown(f"Section {point['section_id']} · {point['heading']}")
        st.write(point["text"])
        render_source_button(
            f"Source § {point['section_id']}",
            point["section_id"],
            point["quote"],
            bill_id,
            f"prov-{point['section_id']}-{index}",
        )
with summary_details:
    with st.expander("Objectives, dates, and obligations", expanded=True):
        st.markdown("**Objectives**")
        for point in analysis["summary"]["objectives"]:
            st.write(f"Section {point['section_id']}: {point['text']}")
        st.markdown("**Dates**")
        for point in analysis["summary"]["dates"] or [{"text": "No date found in the revised text.", "section_id": "—"}]:
            st.write(f"Section {point['section_id']}: {point['text']}")
        st.markdown("**Obligations**")
        for point in analysis["summary"]["obligations"]:
            st.write(f"Section {point['section_id']}: {point['text']}")

valid_ids = {section["section_id"] for section in previous["sections"]} | {
    section["section_id"] for section in revised["sections"]
}
if st.session_state.get("focus_section") not in valid_ids or st.session_state.get("focus_bill") != bill_id:
    initial = (ids or [revised["sections"][0]["section_id"]])[0]
    set_focus(initial, "", bill_id)

focus_id = st.session_state.focus_section
with st.sidebar:
    st.divider()
    st.subheader(f"Sources · section {focus_id}")
    st.caption("Use any Source button in the analysis to inspect its original wording here.")
    source_tabs = st.tabs(["Previous", "Revised"])
    for tab, document, label in (
        (source_tabs[0], previous, "Previous"),
        (source_tabs[1], revised, "Revised"),
    ):
        with tab:
            st.caption(f"{label} · {document['version_label']}")
            found = section_body(document, focus_id)
            if found is None:
                st.caption("This section is not in this version.")
            else:
                st.markdown(f"*{html.escape(found['heading'])}*")
                st.markdown(
                    f'<div class="source">{mark_quote(found["text"], st.session_state.get("focus_quote", ""))}</div>',
                    unsafe_allow_html=True,
                )
                st.markdown(f"[Open the public collection]({document['source_url']})")
    st.caption(revised["notice"])

st.divider()
st.markdown('<p class="panel-label">Ask Legislative AI</p>', unsafe_allow_html=True)
st.caption("Answers about the revised version use its sections. Questions about what changed use this pair's diff.")
if st.session_state.get("queued_question"):
    st.session_state.question = st.session_state.queued_question
    st.session_state.queued_question = ""
    st.session_state.ask_now = True

question = st.text_input("Question", key="question", placeholder="What has changed in the revised version?")
example_cols = st.columns(3)
examples = [
    "What has changed in the revised version?",
    "How often must reports be submitted?",
    "What is the criminal penalty?",
]
for column, example in zip(example_cols, examples):
    with column:
        if st.button(example, key=f"ex-{example}"):
            st.session_state.queued_question = example
            st.rerun()

asked = st.button("Ask", type="primary")
if asked or st.session_state.get("ask_now"):
    st.session_state.ask_now = False
    if question.strip():
        with st.spinner("Checking the loaded text"):
            st.session_state.answer = pipeline.ask(
                conn,
                bill_id,
                revised_version,
                question,
                None if previous_version == revised_version else analysis["comparison"],
                use_model,
            )
            st.session_state.answer_key = (bill_id, previous_version, revised_version, question.strip())

answer_key = st.session_state.get("answer_key")
answer = st.session_state.get("answer")
if answer and answer_key == (bill_id, previous_version, revised_version, question.strip()):
    if answer["insufficient_evidence"]:
        st.markdown(f'<div class="gap">{html.escape(answer["answer"])}</div>', unsafe_allow_html=True)
    else:
        st.write(answer["answer"])
    st.caption(f"Answer source: {answer['mode']}.")
    for index, citation in enumerate(answer.get("citations") or []):
        st.caption(f"Section {citation['section_id']} · {citation.get('heading', '')}")
        render_source_button(
            f"Open cited section {citation['section_id']}",
            citation["section_id"],
            citation.get("quote", ""),
            bill_id,
            f"cite-{citation['section_id']}-{index}",
        )

st.divider()
st.markdown('<p class="panel-label">Document context</p>', unsafe_allow_html=True)
is_upload = revised.get("jurisdiction") == "Uploaded file"
st.caption(
    "Generate a portable, evidence-grounded context pack from the uploaded document."
    if is_upload
    else "Generate a portable, evidence-grounded context pack from the selected document."
)
context_key = (bill_id, revised_version, analysis["summary"].get("mode"))
if st.button("Generate context", type="secondary"):
    st.session_state.document_context = pipeline.context_for_analysis(analysis)
    st.session_state.document_context_key = context_key
document_context = st.session_state.get("document_context")
if document_context and st.session_state.get("document_context_key") == context_key:
    st.text_area(
        "Generated context preview",
        document_context,
        height=600,
        help="Scroll to inspect the complete generated context before downloading the PDF.",
    )
    st.download_button(
        "Download context",
        data=text_to_pdf(document_context, f"{revised['title']} — Document context"),
        file_name=f"{bill_id}-{revised_version}-context.pdf",
        mime="application/pdf",
    )

st.markdown('<p class="panel-label">Impact</p>', unsafe_allow_html=True)
st.caption(analysis["impact"]["disclaimer"])
for item in analysis["impact"]["items"]:
    st.markdown(f"**{item['stakeholder']}** · section {item['section_id']}")
    st.write(item["implication"])
    st.caption(item["quote"])
report = build_report(analysis, answer if answer_key == (bill_id, previous_version, revised_version, question.strip()) else None)
st.download_button(
    "Download analysis PDF",
    data=text_to_pdf(report, f"{revised['title']} — Legislative analysis"),
    file_name=f"{bill_id}-{revised_version}-analysis.pdf",
    mime="application/pdf",
)

if use_model and st.session_state.get("model_view_key") != model_view_key:
    with st.spinner("Enriching the analysis with the language model"):
        st.session_state.model_view = pipeline.view(
            conn, bill_id, previous_version, revised_version, True
        )
        st.session_state.model_view_key = model_view_key
    st.rerun()
