# Legislative Intelligence AI

Proof of concept for reading a selected bill, summarizing the revised version, comparing it with an earlier version, and answering questions with the original section attached.

The workspace loads published bill XML from [GovInfo](https://www.govinfo.gov/app/collection/bills). Choose a Congress, bill type, and number, then fetch it. The summary and the version comparison run on the text GovInfo returns. Use **Refresh this bill from GovInfo** to pull the current files again.

## Run

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

The workspace opens with 8 sample documents. Pick a bill and both the summary and the version difference update together.

### Search and document context

- Use **Search the workspace** in the sidebar to search every loaded bill and uploaded document. Results open the matching version and section directly.
- Use **Search official sources** to query the GovInfo Congressional Bills collection by keyword or bill citation. Results show official modification dates and can load all published XML versions into the comparison view.
- After selecting or uploading a document, choose **Generate context** to create a grounded Markdown context pack containing metadata, the validated overview, key duties and dates, and section-labeled source excerpts.
- Context packs instruct downstream models to answer only from the included evidence and can be downloaded as PDF files for reuse.

Seeded files in `data/bills` are copies of public GovInfo packages so the workspace still opens if the network is unavailable. Impact notes are inferences, not legal advice.

## What runs without an API key

- Section parsing and SQLite storage
- A word-level diff (`difflib`) for additions, deletions, and modifications
- A summary, dates, and duties taken from the revised text
- Answers limited to sections of the selected version, or an explicit insufficient-evidence response
- An impact note labeled as inference, not legal advice
- A downloadable markdown report

## Optional model

Copy `.env.example` to `.env` and set `LLM_API_KEY`. When configured, the app uses the model automatically for summaries, diff explanations, and answers. A result is kept only when its quotes match the source text or the diff hunk. If the call fails, the text-based result stays on screen.

For Streamlit Community Cloud, add the model key under **App settings → Secrets** instead of committing `.env`. Official search uses GovInfo's public index and does not need a data.gov key.

```toml
LLM_API_KEY = "your-openai-key"
```

Comparison questions are answered from the diff, not from a vector database. Other questions search the sections of the revised version currently selected.

## Upload a document

Use **Upload a document** in the sidebar. PDF, Word (`.docx`), GovInfo XML, HTML, and text files are accepted. The file is preprocessed into sections before the summary and comparison run. A text-based PDF is required; a scanned image PDF has no extractable text.

Two uploads that share a bill number, or the same file name with versions such as `ih` and `rh`, can be compared.

You can also add a prepared `.txt` file under `data/bills`:

```text
BILL_ID: hr4100-119
TITLE: Sample Federal Reporting Modernization Act
VERSION: rh
VERSION_LABEL: Reported
PUBLISHED: 2026-03-04
SOURCE_URL: https://www.govinfo.gov/app/collection/bills

SECTION 1. Short title.
This Act may be cited as the "Sample Federal Reporting Modernization Act".
```

Use the same `BILL_ID` and a different `VERSION` to create a comparison pair.

## Checks

```powershell
py -3.11 -m unittest discover -s tests -v
```

## Out of scope

Authentication, subscriptions, alerts, nationwide monitoring, large-scale ingestion, and production hosting.
