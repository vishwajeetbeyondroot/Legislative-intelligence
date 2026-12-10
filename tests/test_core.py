import tempfile
import unittest
from pathlib import Path

from src.compare import apply_explanations, compare_documents, display_pair, revision_pair
from src.models import Document, Section
from src.parse import parse_bill
from src import pipeline, store
from src.qa import answer_question
from src.summary import build_summary

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def load(name: str) -> Document:
    path = FIXTURES / name
    return parse_bill(path.read_text(encoding="utf-8"), path.name)


def section(section_id: str, heading: str, text: str) -> Section:
    return Section(section_id, heading, text, 0)


def mini(sections: list[Section]) -> Document:
    return Document(
        doc_id="sample:a",
        bill_id="sample",
        title="Sample",
        version="a",
        version_label="A",
        jurisdiction="US Federal",
        published="2026-01-01",
        source_url="https://www.govinfo.gov/app/collection/bills",
        status="Proposed sample",
        sample=True,
        notice="Sample",
        sections=sections,
    )


class OfficialBillTests(unittest.TestCase):
    def test_govinfo_xml_keeps_the_operative_amendment(self):
        from src.govinfo import parse_uslm

        xml_text = (FIXTURES / "BILLS-119hr2140rh.xml").read_text(encoding="utf-8")
        document = parse_uslm(
            xml_text,
            package="BILLS-119hr2140rh",
            version="rh",
            version_label="Reported in House",
            congress=119,
            kind="hr",
            number=2140,
        )
        self.assertEqual(document.bill_id, "hr2140-119")
        self.assertIn("Diesel Emissions Reduction Act of 2025", document.title)
        operative = next(section for section in document.sections if section.section_id == "2")
        self.assertIn("2029", operative.text)
        self.assertIn("striking", operative.text)
        summary = build_summary(document)
        self.assertIn("2029", summary["overview"])

    def test_official_search_versions_extend_the_fetch_list(self):
        from unittest.mock import patch

        from src import govinfo

        requested = []

        def fake_load(package, version, label, congress, kind, number):
            requested.append((version, label))
            return None

        with patch("src.govinfo._load_version", side_effect=fake_load):
            govinfo.fetch_bill(119, "hr", 1, extra_versions=["eah", "ih", "bad-1"])
        self.assertIn(("eah", "EAH"), requested)
        self.assertEqual(sum(1 for version, _label in requested if version == "ih"), 1)

    def test_house_resolution_does_not_probe_senate_calendar_version(self):
        from unittest.mock import patch

        from src import govinfo

        requested = []

        def fake_load(package, version, label, congress, kind, number):
            requested.append(version)
            return None

        with patch("src.govinfo._load_version", side_effect=fake_load):
            govinfo.fetch_bill(119, "hres", 1693)
        self.assertIn("ih", requested)
        self.assertNotIn("pcs", requested)

    def test_resolution_xml_is_not_reported_as_missing(self):
        from unittest.mock import patch

        from src import govinfo

        xml = b"""<?xml version="1.0"?>
<resolution>
  <dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">119th CONGRESS: Sample Resolution</dc:title>
  <dc:date xmlns:dc="http://purl.org/dc/elements/1.1/">2025-04-30</dc:date>
  <legis-body>
    <section>
      <enum>1.</enum>
      <header>Short title.</header>
      <text>This resolution may be cited as the Sample Resolution.</text>
    </section>
  </legis-body>
</resolution>
"""
        self.assertTrue(govinfo.is_uslm(xml))
        self.assertFalse(govinfo.is_uslm(b"<!DOCTYPE html><html></html>"))
        with patch("src.govinfo.download_xml", return_value=xml):
            documents, notes = govinfo.fetch_bill(119, "hres", 9)
        self.assertTrue(documents)
        self.assertNotIn("no published XML", " ".join(notes))
        self.assertEqual(documents[0].title, "Sample Resolution")

    def test_official_search_uses_the_public_index_without_a_demo_key(self):
        import json
        from unittest.mock import patch

        from src.official import search_official_bills

        payload = {
            "resultSet": [
                {
                    "line2": "Congressional Bills. Introduced in House. Monday, March 10, 2025.",
                    "fieldMap": {"packageid": "BILLS-119hr2001ih", "title": "Action for Dental Health Act"},
                },
                {
                    "line2": "Congressional Bills. Engrossed in House. Monday, July 20, 2026.",
                    "fieldMap": {"packageid": "BILLS-119hr2001eh", "title": "Action for Dental Health Act"},
                },
            ]
        }

        def fake_open(request, timeout=0):
            self.assertNotIn("DEMO_KEY", request.full_url)
            self.assertIn("wssearch/search", request.full_url)

            class Response:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self):
                    return json.dumps(payload).encode("utf-8")

            return Response()

        with patch.dict("os.environ", {"GOVINFO_API_KEY": ""}, clear=False), patch(
            "src.official.urllib.request.urlopen", side_effect=fake_open
        ):
            results = search_official_bills("dental health", 119, revised_only=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["number"], 2001)
        self.assertEqual(results[0]["versions"], ["ih", "eh"])
        self.assertEqual(results[0]["last_modified"], "2026-07-20")


class ParseTests(unittest.TestCase):
    def test_enrolled_bill_with_unknown_publication_date_loads(self):
        path = ROOT / "data" / "bills" / "hr1830-119-enr.txt"
        document = parse_bill(path.read_text(encoding="utf-8"), path.name)
        self.assertEqual(document.version, "enr")
        self.assertEqual(document.published, "Unknown")

    def test_sample_bill_keeps_section_ids(self):
        document = load("hr4100-119-ih.txt")
        self.assertEqual(document.bill_id, "hr4100-119")
        self.assertEqual([item.section_id for item in document.sections], ["1", "2", "3", "4(a)", "4(b)", "5"])
        self.assertTrue(document.sample)

    def test_missing_section_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_bill("BILL_ID: hr1-119\nTITLE: T\nVERSION: ih\nVERSION_LABEL: Introduced\nPUBLISHED: 2026-01-01\n")


class CompareTests(unittest.TestCase):
    def test_punctuation_only_is_not_a_substantive_change(self):
        previous = mini([section("4(b)", "Reporting frequency", "Reports shall be submitted annually.")])
        revised = mini([section("4(b)", "Reporting frequency", "Reports shall be submitted annually")])
        result = compare_documents(previous, revised)
        self.assertEqual(result["substantive_changes"], [])

    def test_introduced_to_reported_highlights_the_frequency_change(self):
        result = compare_documents(load("hr4100-119-ih.txt"), load("hr4100-119-rh.txt"))
        frequency = next(item for item in result["sections"] if item["section_id"] == "4(b)")
        self.assertEqual(frequency["status"], "modified")
        self.assertIn('class="del"', frequency["previous_html"])
        self.assertIn("annually", frequency["previous_html"])
        self.assertIn('class="add"', frequency["revised_html"])
        self.assertIn("quarterly", frequency["revised_html"])
        added = [item["section_id"] for item in result["sections"] if item["status"] == "added"]
        self.assertIn("7", added)
        self.assertEqual(next(item for item in result["sections"] if item["section_id"] == "1")["status"], "unchanged")
        summaries = " ".join(item["summary"] for item in result["substantive_changes"])
        self.assertIn("annually", summaries)
        self.assertIn("quarterly", summaries)

    def test_reported_to_engrossed_updates_the_difference(self):
        result = compare_documents(load("hr4100-119-rh.txt"), load("hr4100-119-eh.txt"))
        summaries = " ".join(item["summary"] for item in result["substantive_changes"])
        quotes = " ".join(item["previous_quote"] for item in result["substantive_changes"])
        self.assertIn("$4,000,000", summaries + " ".join(item["revised_quote"] for item in result["substantive_changes"]))
        self.assertNotIn("annually", quotes)

    def test_model_explanation_must_echo_the_diff(self):
        comparison = compare_documents(load("hr4100-119-ih.txt"), load("hr4100-119-rh.txt"))
        target = next(
            item
            for item in comparison["substantive_changes"]
            if item["section_id"] == "4(b)" and item["type"] == "modification"
        )
        original = target["summary"]
        apply_explanations(
            comparison,
            {
                "changes": [
                    {
                        "section_id": "4(b)",
                        "type": "modification",
                        "summary": "Section 4(b) changes the duty in a way the diff did not state.",
                        "previous_quote": "yearly",
                        "revised_quote": "quarterly",
                    }
                ]
            },
        )
        self.assertEqual(target["summary"], original)
        self.assertEqual(target["source"], "diff")

        fresh = compare_documents(load("hr4100-119-ih.txt"), load("hr4100-119-rh.txt"))
        real = next(
            item
            for item in fresh["substantive_changes"]
            if item["section_id"] == "4(b)" and item["type"] == "modification"
        )
        apply_explanations(
            fresh,
            {
                "changes": [
                    {
                        "section_id": "4(b)",
                        "type": "modification",
                        "summary": 'Section 4(b) changes the reporting frequency from annually to quarterly.',
                        "previous_quote": real["previous_quote"],
                        "revised_quote": real["revised_quote"],
                    }
                ]
            },
        )
        self.assertEqual(real["source"], "llm")
        self.assertIn("quarterly", real["summary"])

        indexed = compare_documents(load("hr4100-119-ih.txt"), load("hr4100-119-rh.txt"))
        indexed_change = next(
            item
            for item in indexed["substantive_changes"]
            if item["section_id"] == "4(b)" and item["type"] == "modification"
        )
        hunk_index = next(
            index
            for index, item in enumerate(indexed["substantive_changes"])
            if item is indexed_change
        )
        apply_explanations(
            indexed,
            {
                "changes": [
                    {
                        "hunk_index": hunk_index,
                        "section_id": "4(b)",
                        "type": "modification",
                        "summary": "Section 4(b) changes the reporting frequency from annually to quarterly.",
                    }
                ]
            },
        )
        self.assertEqual(indexed_change["source"], "llm")

    def test_renumbered_text_is_not_treated_as_a_rewrite(self):
        previous = mini([section("1", "Action for Dental Health", "Section 340G is amended by striking $13,903,000.")])
        previous.version = "ih"
        previous.published = "2025-03-10"
        revised = mini(
            [
                section("1", "Short title", 'This Act may be cited as the "Action for Dental Health Act".'),
                section("2", "Action for Dental Health", "Section 340G is amended by striking $13,903,000."),
            ]
        )
        revised.version = "eh"
        revised.published = "2026-07-20"
        result = compare_documents(previous, revised)
        by_status = {item["section_id"]: item["status"] for item in result["sections"]}
        self.assertEqual(by_status["2"], "unchanged")
        self.assertEqual(by_status["1"], "added")
        self.assertIsNone(revision_pair([previous, revised]))
        self.assertEqual(display_pair([previous, revised]), ("ih", "eh"))

        edited = mini(
            [
                section("1", "Short title", 'This Act may be cited as the "Action for Dental Health Act".'),
                section("2", "Action for Dental Health", "Section 340G is amended by striking $15,000,000."),
            ]
        )
        edited.version = "eh"
        edited.published = "2026-07-20"
        changed = compare_documents(previous, edited)
        self.assertEqual(next(item for item in changed["sections"] if item["section_id"] == "2")["status"], "modified")
        self.assertEqual(revision_pair([previous, edited]), ("ih", "eh"))

    def test_payment_bill_drops_the_waiver_and_adds_interest(self):
        result = compare_documents(load("hr118-119-ih.txt"), load("hr118-119-rh.txt"))
        by_status = {item["section_id"]: item["status"] for item in result["sections"]}
        self.assertEqual(by_status["6"], "deleted")
        self.assertEqual(by_status["7"], "added")
        self.assertEqual(by_status["4"], "modified")


class SummaryAndAnswerTests(unittest.TestCase):
    def test_impact_cites_a_duty_not_the_short_title(self):
        from src.impact import build_impact

        impact = build_impact(load("hr4100-119-rh.txt"))
        self.assertTrue(impact["items"])
        for item in impact["items"]:
            self.assertNotEqual(item["section_id"], "1")
            self.assertNotIn("may be cited", item["quote"].lower())

    def test_summary_follows_the_revised_version(self):
        introduced = build_summary(load("hr4100-119-ih.txt"))
        engrossed = build_summary(load("hr4100-119-eh.txt"))
        self.assertIn("report program results to the Director.", introduced["overview"])
        self.assertNotIn("$4,000,000", introduced["overview"])
        self.assertIn("authorize funds", engrossed["overview"])
        self.assertTrue(any("$4,000,000" in item["quote"] for item in engrossed["provisions"]))

    def test_frequency_question_cites_the_revised_section(self):
        result = answer_question(
            "How often must reports be submitted?",
            load("hr4100-119-rh.txt"),
        )
        self.assertFalse(result["insufficient_evidence"])
        self.assertEqual(result["citations"][0]["section_id"], "4(b)")
        self.assertIn("quarterly", result["answer"].lower())

    def test_unsupported_question_has_no_citation(self):
        result = answer_question("What is the criminal penalty?", load("hr4100-119-rh.txt"))
        self.assertTrue(result["insufficient_evidence"])
        self.assertEqual(result["citations"], [])

    def test_change_question_uses_the_diff(self):
        comparison = compare_documents(load("hr4100-119-ih.txt"), load("hr4100-119-rh.txt"))
        result = answer_question("What has changed in the revised version?", load("hr4100-119-rh.txt"), comparison)
        self.assertFalse(result["insufficient_evidence"])
        self.assertIn("quarterly", result["answer"])
        self.assertIn("annually", result["answer"])
        self.assertTrue(result["citations"])

    def test_answer_stays_on_the_selected_bill(self):
        result = answer_question(
            "How often must a recipient report project status?",
            load("s220-119-es.txt"),
        )
        self.assertEqual(result["citations"][0]["section_id"], "6")
        self.assertIn("annually", result["answer"].lower())
        self.assertNotIn("quarterly", result["answer"].lower())


class PipelineTests(unittest.TestCase):
    def test_loading_builds_eight_documents_and_both_panels(self):
        with tempfile.TemporaryDirectory() as temp:
            connection = store.connect(Path(temp) / "legislative.db")
            try:
                _, errors = pipeline.startup(connection, FIXTURES)
                self.assertEqual(errors, [])
                bills = store.list_bills(connection)
                self.assertEqual(len(bills), 4)
                self.assertEqual(sum(item["version_count"] for item in bills), 8)
                self.assertEqual(store.analyzed_count(connection), 8)
                reported = pipeline.view(connection, "hr4100-119", "ih", "rh", False)
                engrossed = pipeline.view(connection, "hr4100-119", "rh", "eh", False)
                self.assertIn("quarterly schedule", reported["summary"]["overview"])
                self.assertIn("authorize funds", engrossed["summary"]["overview"])
                reported_changes = " ".join(item["summary"] for item in reported["comparison"]["substantive_changes"])
                engrossed_changes = " ".join(
                    item["revised_quote"] for item in engrossed["comparison"]["substantive_changes"]
                )
                self.assertIn("annually", reported_changes)
                self.assertIn("$4,000,000", engrossed_changes)
                self.assertNotEqual(reported["summary"]["overview"], engrossed["summary"]["overview"])
            finally:
                connection.close()

    def test_workspace_search_returns_direct_section_target(self):
        with tempfile.TemporaryDirectory() as temp:
            connection = store.connect(Path(temp) / "legislative.db")
            try:
                pipeline.startup(connection, FIXTURES)
                results = pipeline.search_workspace(connection, "submitted quarterly")
                self.assertTrue(results)
                self.assertEqual(results[0]["bill_id"], "hr4100-119")
                self.assertEqual(results[0]["section_id"], "4(b)")
            finally:
                connection.close()

    def test_context_pack_contains_grounded_sections(self):
        with tempfile.TemporaryDirectory() as temp:
            connection = store.connect(Path(temp) / "legislative.db")
            try:
                pipeline.startup(connection, FIXTURES)
                analysis = pipeline.view(connection, "hr4100-119", "ih", "rh", False)
                context = pipeline.context_for_analysis(analysis)
                self.assertIn("Answer only from the source excerpts", context)
                self.assertIn("### Section 4(b)", context)
                self.assertIn("quarterly", context)
            finally:
                connection.close()

    def test_pdf_export_is_readable(self):
        import io

        from pypdf import PdfReader
        from src.pdf import text_to_pdf

        payload = text_to_pdf("# Analysis\n\nSection 4 requires quarterly reports.", "Test analysis")
        self.assertTrue(payload.startswith(b"%PDF-1.4"))
        reader = PdfReader(io.BytesIO(payload))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("quarterly reports", extracted)

    def test_official_package_id_and_congress_link(self):
        from src.official import _subject_terms, congress_url, is_revised_version, parse_package_id

        self.assertEqual(parse_package_id("BILLS-119hr2140rh"), (119, "hr", 2140, "rh"))
        self.assertIsNone(parse_package_id("BILLSTATUS-119hr2140"))
        self.assertEqual(
            congress_url(119, "hr", 2140),
            "https://www.congress.gov/bill/119th-congress/house-bill/2140",
        )
        self.assertEqual(_subject_terms("Which are the latest changes in the bill?"), "")
        self.assertEqual(_subject_terms("latest changes in artificial intelligence bills"), "artificial intelligence")
        self.assertFalse(is_revised_version("ih"))
        self.assertTrue(is_revised_version("rh"))

    def test_large_document_model_payload_is_bounded(self):
        sections = [
            Section(str(index), f"Heading {index}", (f"Section {index} source text. " * 1000), index)
            for index in range(100)
        ]
        document = mini(sections)
        payload = pipeline._bounded_sections(document, ["99", "50"], max_chars=20000)
        self.assertLessEqual(sum(len(item["text"]) + len(item["heading"]) + 80 for item in payload), 20200)
        self.assertEqual(payload[0]["section_id"], "99")
        self.assertEqual(payload[1]["section_id"], "50")


class PreprocessTests(unittest.TestCase):
    def test_plain_text_sections_are_detected(self):
        from src.preprocess import preprocess

        text = (
            "Upload Test Act\n"
            "March 14, 2025\n"
            "SEC. 1. Short title.\n"
            "This Act may be cited as the Upload Test Act.\n"
            "SEC. 2. Duty.\n"
            "The Secretary shall publish the report.\n"
        )
        document = preprocess(text.encode("utf-8"), "upload-test-ih.txt")
        self.assertEqual(document.version, "ih")
        self.assertEqual([item.section_id for item in document.sections], ["1", "2"])
        self.assertIn("publish the report", document.sections[1].text)
        self.assertEqual(document.published, "2025-03-14")

    def test_unstructured_text_is_split_into_parts(self):
        from src.preprocess import preprocess

        document = preprocess(b"The agency shall keep a public record of each filing.", "notes.txt")
        self.assertEqual(document.sections[0].heading, "Part 1")
        self.assertIn("public record", document.sections[0].text)

    def test_html_and_word_extract_section_text(self):
        from src.preprocess import preprocess

        page = (
            "<html><body><h1>Sample Filing</h1>"
            "<p>SEC. 1. Short title.</p><p>This Act may be cited as the Filing Act.</p>"
            "</body></html>"
        )
        html_doc = preprocess(page.encode("utf-8"), "filing.html")
        self.assertEqual(html_doc.sections[0].section_id, "1")
        self.assertIn("Filing Act", html_doc.sections[0].text)

        word = _docx("SEC. 1. Short title.\nThis Act may be cited as the Word Act.")
        word_doc = preprocess(word, "word-bill.docx")
        self.assertIn("Word Act", word_doc.sections[0].text)

    def test_pdf_text_is_sectioned(self):
        from src.preprocess import preprocess

        document = preprocess(_pdf(), "committee-print.pdf")
        self.assertIn("publish the report", " ".join(item.text for item in document.sections))

    def test_govinfo_xml_upload_uses_the_bill_parser(self):
        from src.preprocess import preprocess

        payload = (FIXTURES / "BILLS-119hr2140rh.xml").read_bytes()
        document = preprocess(payload, "BILLS-119hr2140rh.xml")
        self.assertEqual(document.bill_id, "hr2140-119")
        self.assertIn("2029", document.sections[1].text)


def _docx(text: str) -> bytes:
    import io
    import zipfile

    paragraphs = []
    for line in text.splitlines():
        escaped = line.replace("&", "&amp;").replace("<", "&lt;")
        paragraphs.append(
            "<w:p><w:r><w:t xml:space=\"preserve\">" + escaped + "</w:t></w:r></w:p>"
        )
    document = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
        "<w:body>" + "".join(paragraphs) + "</w:body></w:document>"
    )
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
        "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/word/document.xml\" "
        "ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
        "</Types>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def _pdf() -> bytes:
    stream = (
        b"BT /F1 12 Tf 72 720 Td (SEC. 1. Short title.) Tj "
        b"0 -20 Td (This Act may be cited as the Pdf Act.) Tj "
        b"0 -30 Td (SEC. 2. Duty.) Tj "
        b"0 -20 Td (The Secretary shall publish the report.) Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    parts = [b"%PDF-1.4\n"]
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(sum(len(part) for part in parts))
        parts.append(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_at = sum(len(part) for part in parts)
    xref = [f"xref\n0 {len(objects) + 1}\n".encode("ascii"), b"0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref.append(f"{offset:010d} 00000 n \n".encode("ascii"))
    trailer = (
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode("ascii")
    )
    return b"".join(parts + xref + [trailer])


if __name__ == "__main__":
    unittest.main()
