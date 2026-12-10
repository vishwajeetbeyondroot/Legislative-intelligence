from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from src.llm import load_env

SEARCH_URL = "https://api.govinfo.gov/search"
PUBLIC_SEARCH_URL = "https://www.govinfo.gov/wssearch/search"
MONTHS = {
    "january": "01",
    "february": "02",
    "march": "03",
    "april": "04",
    "may": "05",
    "june": "06",
    "july": "07",
    "august": "08",
    "september": "09",
    "october": "10",
    "november": "11",
    "december": "12",
}
PACKAGE_RE = re.compile(
    r"^BILLS-(\d+)(hconres|sconres|hjres|sjres|hres|sres|hr|s)(\d+)([a-z]+)$",
    re.I,
)
USER_AGENT = "LegislativeIntelligencePoC/1.0 (official federal data search)"
INTRODUCED_VERSIONS = {"ih", "is"}
INTENT_WORDS = {
    "which", "what", "are", "is", "the", "a", "an", "latest", "recent", "new",
    "changes", "change", "changed", "revised", "revision", "updated", "updates",
    "in", "to", "of", "from", "bill", "bills", "official", "document", "documents",
    "show", "give", "find", "me", "congress", "legislation",
}


def search_official_bills(
    query: str,
    congress: int,
    limit: int = 20,
    revised_only: bool = True,
) -> list[dict]:
    """Search official GovInfo bill packages and group versions by bill."""
    cleaned = " ".join(query.split())[:300]
    if len(cleaned) < 2:
        return []
    load_env()
    terms = _subject_terms(cleaned)
    official_query = f"collection:BILLS congress:{int(congress)}"
    if terms:
        official_query += f" ({terms})"
    key = (os.environ.get("GOVINFO_API_KEY") or os.environ.get("DATA_GOV_API_KEY") or "").strip()
    if key:
        try:
            payload = _post_json(
                SEARCH_URL + "?" + urllib.parse.urlencode({"api_key": key}),
                {
                    "query": official_query,
                    "pageSize": "200",
                    "offsetMark": "*",
                    "resultLevel": "package",
                    "sorts": [{"field": "lastModified", "sortOrder": "DESC"}],
                },
            )
            rows = _rows_from_api(payload)
        except urllib.error.HTTPError as exc:
            if exc.code not in {403, 429}:
                raise ValueError(f"GovInfo search failed with HTTP {exc.code}.") from exc
            rows = _public_revised_rows(official_query, congress, revised_only, limit)
    else:
        rows = _public_revised_rows(official_query, congress, revised_only, limit)
    return _group_bills(rows, congress, revised_only, limit)


def _public_revised_rows(query: str, congress: int, revised_only: bool, limit: int) -> list[dict]:
    rows: list[dict] = []
    page_size = 80
    deadline = time.monotonic() + 45
    for offset in range(0, page_size * 10, page_size):
        if offset and time.monotonic() >= deadline:
            break
        page = _rows_from_public(_public_search(query, offset=offset, page_size=page_size))
        rows.extend(page)
        if len(_group_bills(rows, congress, revised_only, limit)) >= limit or len(page) < page_size:
            break
    return rows


def _public_search(query: str, offset: int = 0, page_size: int = 80) -> dict:
    return _post_json(
        PUBLIC_SEARCH_URL,
        {"query": query, "offset": offset, "pageSize": page_size, "historical": False},
    )


def _post_json(url: str, body: dict) -> dict:
    request_body = json.dumps(body).encode("utf-8")
    last_error: Exception | None = None
    for _attempt in range(2):
        request = urllib.request.Request(
            url,
            data=request_body,
            headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as exc:
            last_error = exc
            if "10013" not in str(getattr(exc, "reason", exc)):
                break
    raise ValueError("GovInfo search is temporarily unreachable.") from last_error


def _rows_from_api(payload: dict) -> list[dict]:
    rows = []
    for raw in payload.get("results") or []:
        rows.append(
            {
                "package_id": str(raw.get("packageId") or ""),
                "title": str(raw.get("title") or ""),
                "modified": str(raw.get("lastModified") or raw.get("dateIssued") or ""),
            }
        )
    return rows


def _rows_from_public(payload: dict) -> list[dict]:
    rows = []
    for raw in payload.get("resultSet") or []:
        fields = raw.get("fieldMap") or {}
        rows.append(
            {
                "package_id": str(fields.get("packageid") or ""),
                "title": str(fields.get("title") or ""),
                "modified": _iso_date(str(raw.get("line2") or "")),
            }
        )
    return rows


def _iso_date(text: str) -> str:
    match = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})",
        text,
        re.I,
    )
    if not match:
        return ""
    month = MONTHS[match.group(1).lower()]
    return f"{match.group(3)}-{month}-{int(match.group(2)):02d}"


def _group_bills(rows: list[dict], congress: int, revised_only: bool, limit: int) -> list[dict]:
    grouped: dict[tuple[int, str, int], dict] = {}
    for raw in rows:
        parsed = parse_package_id(raw["package_id"])
        if parsed is None:
            continue
        found_congress, kind, number, version = parsed
        if found_congress != int(congress):
            continue
        identity = (found_congress, kind, number)
        item = grouped.setdefault(
            identity,
            {
                "congress": found_congress,
                "kind": kind,
                "number": number,
                "title": raw["title"] or f"{kind.upper()} {number}",
                "date_issued": raw["modified"][:10],
                "last_modified": raw["modified"],
                "versions": [],
                "packages": [],
                "govinfo_url": f"https://www.govinfo.gov/app/details/{raw['package_id']}",
                "congress_url": congress_url(found_congress, kind, number),
            },
        )
        if version not in item["versions"]:
            item["versions"].append(version)
            item["packages"].append(raw["package_id"])
        if raw["modified"] >= item["last_modified"]:
            item["last_modified"] = raw["modified"]
            item["date_issued"] = raw["modified"][:10]
            if raw["title"]:
                item["title"] = raw["title"]
            item["govinfo_url"] = f"https://www.govinfo.gov/app/details/{raw['package_id']}"
    results = list(grouped.values())
    if revised_only:
        results = [
            item for item in results
            if any(version not in INTRODUCED_VERSIONS for version in item["versions"])
        ]
    results.sort(key=lambda item: item["last_modified"], reverse=True)
    return results[:limit]


def _subject_terms(query: str) -> str:
    """Remove natural-language change intent while retaining a bill citation or topic."""
    tokens = re.findall(r"[a-z0-9.]+", query.lower())
    useful = [token for token in tokens if token not in INTENT_WORDS]
    return " ".join(useful)


def is_revised_version(version: str) -> bool:
    return version.lower().strip() not in INTRODUCED_VERSIONS


def parse_package_id(package_id: str) -> tuple[int, str, int, str] | None:
    match = PACKAGE_RE.fullmatch(package_id.strip())
    if not match:
        return None
    congress, kind, number, version = match.groups()
    return int(congress), kind.lower(), int(number), version.lower()


def congress_url(congress: int, kind: str, number: int) -> str:
    names = {
        "hr": "house-bill",
        "s": "senate-bill",
        "hjres": "house-joint-resolution",
        "sjres": "senate-joint-resolution",
        "hconres": "house-concurrent-resolution",
        "sconres": "senate-concurrent-resolution",
        "hres": "house-resolution",
        "sres": "senate-resolution",
    }
    slug = names.get(kind, kind)
    return f"https://www.congress.gov/bill/{int(congress)}th-congress/{slug}/{int(number)}"
