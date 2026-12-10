from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from src.llm import load_env

SEARCH_URL = "https://api.govinfo.gov/search"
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
    limit: int = 10,
    revised_only: bool = True,
) -> list[dict]:
    """Search official GovInfo bill packages and group versions by bill."""
    cleaned = " ".join(query.split())[:300]
    if len(cleaned) < 2:
        return []
    load_env()
    key = os.environ.get("GOVINFO_API_KEY") or os.environ.get("DATA_GOV_API_KEY") or "DEMO_KEY"
    terms = _subject_terms(cleaned)
    official_query = f"collection:BILLS congress:{int(congress)}"
    if terms:
        official_query += f" ({terms})"
    body = {
        "query": official_query,
        "pageSize": "200",
        "offsetMark": "*",
        "resultLevel": "package",
        "sorts": [{"field": "lastModified", "sortOrder": "DESC"}],
    }
    url = SEARCH_URL + "?" + urllib.parse.urlencode({"api_key": key})
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {403, 429} and key == "DEMO_KEY":
            raise ValueError(
                "GovInfo DEMO_KEY is rate-limited. Set GOVINFO_API_KEY in the server environment "
                "(Streamlit Cloud: App settings > Secrets) and retry."
            ) from exc
        raise ValueError(f"GovInfo search failed with HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise ValueError("GovInfo search is temporarily unreachable.") from exc

    grouped: dict[tuple[int, str, int], dict] = {}
    for raw in payload.get("results") or []:
        parsed = parse_package_id(str(raw.get("packageId", "")))
        if parsed is None:
            continue
        found_congress, kind, number, version = parsed
        if found_congress != int(congress):
            continue
        if revised_only and version in INTRODUCED_VERSIONS:
            continue
        identity = (found_congress, kind, number)
        item = grouped.setdefault(
            identity,
            {
                "congress": found_congress,
                "kind": kind,
                "number": number,
                "title": str(raw.get("title") or f"{kind.upper()} {number}"),
                "date_issued": str(raw.get("dateIssued") or ""),
                "last_modified": str(raw.get("lastModified") or ""),
                "versions": [],
                "packages": [],
                "govinfo_url": f"https://www.govinfo.gov/app/details/{raw.get('packageId')}",
                "congress_url": congress_url(found_congress, kind, number),
            },
        )
        item["versions"].append(version)
        item["packages"].append(str(raw.get("packageId")))
        modified = str(raw.get("lastModified") or "")
        if modified > item["last_modified"]:
            item["last_modified"] = modified
            item["title"] = str(raw.get("title") or item["title"])
            item["govinfo_url"] = f"https://www.govinfo.gov/app/details/{raw.get('packageId')}"
    results = list(grouped.values())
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
