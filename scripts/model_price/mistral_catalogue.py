"""Read Mistral's public model catalogue from its page-owned data.

The documentation site renders its model table on the server and embeds its own
model records in the Next.js flight payload. Those records carry the API
identifiers, status, capabilities, and lifecycle dates that the rendered
table omits or abbreviates. This module reads that literal data without executing
JavaScript and joins it to the rendered lifecycle table for replacement names.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

from .errors import SourceError
from .models import normalize_model
from .parsing import date_value
from .text import clean_text

MISTRAL_MODELS_URL = "https://docs.mistral.ai/models"
MISTRAL_PRICING_URL = "https://docs.mistral.ai/inference/pricing"
MISTRAL_LIFECYCLE_URL = "https://docs.mistral.ai/inference/model-lifecycle"
MISTRAL_NEWS_URL = "https://mistral.ai/news/"

FLIGHT_PUSH_RE = re.compile(
    r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S
)
# The model record's identifying prefix. A few family cards publish no version,
# so its absence is part of the shape rather than a reason to skip the record.
MODEL_PREFIX_RE = re.compile(
    r'\{"id":\d+,"slug":"(?P<slug>[^"]+)",'
    r'"version":(?:"(?:[^"\\]|\\.)*"|null),'
    r'"status":"(?P<status>[^"]+)"'
)
MODEL_STATUSES = {
    "ga": "GA",
    "publicPreview": "PublicPreview",
    "labs": "Labs",
    "deprecated": "Deprecated",
    "retired": "Retired",
}
CURRENT_STATUSES = frozenset({"GA", "PublicPreview", "Labs"})


def flight_payload(document: str) -> str:
    """Decode the page's own streamed records without executing its scripts."""
    parts = FLIGHT_PUSH_RE.findall(document)
    if not parts:
        raise SourceError("Mistral model page published no readable model data")
    try:
        return "".join(json.loads(part) for part in parts)
    except ValueError as exc:
        raise SourceError("Mistral model data could not be decoded") from exc


def _string(segment: str, key: str) -> str | None:
    match = re.search(
        r'"' + re.escape(key) + r'":"((?:\\.|[^"\\])*)"', segment
    )
    if not match:
        return None
    try:
        return json.loads('"' + match.group(1) + '"')
    except ValueError as exc:
        raise SourceError(f"Mistral model data published an unreadable {key}") from exc


def _string_array(segment: str, key: str) -> list[str]:
    match = re.search(r'"' + re.escape(key) + r'":\[([^\]]*)\]', segment)
    if not match:
        return []
    try:
        values = json.loads("[" + match.group(1) + "]")
    except ValueError as exc:
        raise SourceError(f"Mistral model data published an unreadable {key}") from exc
    if not isinstance(values, list):
        raise SourceError(f"Mistral model data published an unreadable {key}")
    values = [item for item in values if item is not None]
    if any(not isinstance(item, str) for item in values):
        raise SourceError(f"Mistral model data published an unreadable {key}")
    return values


def _optional_array(segment: str, key: str) -> list[str]:
    """An unreadable introduction property must not suppress price identity."""
    try:
        return _string_array(segment, key)
    except SourceError:
        return []


def _number(segment: str, key: str) -> int | None:
    match = re.search(r'"' + re.escape(key) + r'":(\d+)', segment)
    return int(match.group(1)) if match else None


def _date(segment: str, key: str) -> str | None:
    value = _string(segment, key)
    return date_value(value) if value else None


def model_entries(document: str) -> list[dict[str, Any]]:
    """Read each published model record, merging the copies a page repeats."""
    payload = flight_payload(document)
    matches = list(MODEL_PREFIX_RE.finditer(payload))
    if not matches:
        raise SourceError("Mistral model page published no readable model records")
    found: dict[str, dict[str, Any]] = {}
    for index, match in enumerate(matches):
        end = (
            matches[index + 1].start()
            if index + 1 < len(matches)
            else min(len(payload), match.start() + 12000)
        )
        segment = payload[match.start():end]
        slug = match.group("slug")
        entry = {
            "slug": slug,
            "status": MODEL_STATUSES.get(match.group("status"), match.group("status")),
            "name": _string(segment, "name"),
            "description": _string(segment, "description"),
            "identifiers": {"apiNames": _string_array(segment, "modelIds")},
            "tags": _optional_array(segment, "tags"),
            "capabilities": {
                "features": _optional_array(segment, "features"),
                "input": _optional_array(segment, "inputs"),
                "output": _optional_array(segment, "outputs"),
            },
            "context_window": _number(segment, "contextWindow"),
            "output_token_limit": _number(segment, "maxOutputTokens"),
            "released_at": _date(segment, "releasedAt"),
            "deprecated_at": _date(segment, "deprecatedAt"),
            "retired_at": _date(segment, "retiredAt"),
            "replacement": None,
            "notice_ids": [],
        }
        if not entry["name"]:
            continue
        previous = found.get(slug)
        if previous is None:
            found[slug] = entry
            continue
        for key, value in entry.items():
            if not previous.get(key) and value:
                previous[key] = value
    if not found:
        raise SourceError("Mistral model page published no readable model records")
    return [found[slug] for slug in found]


def _lifecycle_table(document: str) -> str:
    for table in re.findall(r"<table\b.*?</table>", document, re.S):
        if all(
            marker in table
            for marker in (">Deprecation<", ">Retirement<", ">API<")
        ):
            return table
    raise SourceError("Mistral model page has no readable lifecycle table")


def _date_cell(value: str, label: str) -> str | None:
    text = clean_text(value)
    if text in ("", "-"):
        return None
    found = date_value(text)
    if found is None:
        raise SourceError(f"Mistral model published an unreadable {label} date")
    return found


def lifecycle_rows(document: str) -> dict[str, dict[str, Any]]:
    """Read the rendered retirement schedule, keyed by model slug."""
    rows: dict[str, dict[str, Any]] = {}
    table = _lifecycle_table(document)
    for row in re.findall(r"<tr\b.*?</tr>", table, re.S)[1:]:
        cells = re.findall(r"<td\b.*?</td>", row, re.S)
        if len(cells) != 6:
            continue
        slug = re.search(r'href="/models/([^"]+)"', cells[0])
        if not slug:
            continue
        api_ids = [
            clean_text(value)
            for value in re.findall(
                r'data-code-inline="true"[^>]*>\s*<span class="truncate">([^<]+)</span>',
                cells[2],
                re.S,
            )
        ]
        alternative = clean_text(cells[5])
        rows[slug[1]] = {
            "name": clean_text(cells[0]),
            "api_ids": [value for value in api_ids if value and value != "-"],
            "deprecated_at": _date_cell(cells[3], "deprecation"),
            "retired_at": _date_cell(cells[4], "retirement"),
            "replacement": None if alternative in ("", "-") else alternative,
        }
    if not rows:
        raise SourceError("Mistral model page published no readable lifecycle rows")
    return rows


class ScriptLinks(HTMLParser):
    """Keep only script assets the docs page itself loads from its own host."""

    def __init__(self, document: str) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.feed(document)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "script":
            return
        raw = dict(attrs).get("src") or ""
        url = urljoin(MISTRAL_MODELS_URL, raw)
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.netloc == "docs.mistral.ai" and raw:
            self.scripts.append(url)


def discover_bundle(
    client: Any,
    document: str,
    accept: Callable[[str], bool],
    message: str,
) -> tuple[str, str]:
    """Find the page's own data bundle by what it publishes, not by its name.

    The docs site names chunks by content hash, so a pinned build name stops
    matching after any deployment. The page still lists the scripts it loads;
    the first one whose text the caller's own reader can use is the bundle that
    owns this data.
    """
    cache = getattr(client, "_mistral_script_cache", None)
    if cache is None:
        cache = {}
        setattr(client, "_mistral_script_cache", cache)
    for url in dict.fromkeys(ScriptLinks(document).scripts):
        text = cache.get(url)
        if text is None:
            try:
                text = client.get_text(url)
            except (KeyError, SourceError):
                continue
            cache[url] = text
        if accept(text):
            return url, text
    raise SourceError(message)


class MistralCatalogue:
    """Carry one verified model inventory across price, notice, and prose readers."""

    def __init__(self, client: Any) -> None:
        document = client.get_text(MISTRAL_MODELS_URL)
        entries = model_entries(document)
        lifecycle = lifecycle_rows(document)
        by_slug = {entry["slug"]: entry for entry in entries}
        missing = set(lifecycle) - set(by_slug)
        if missing:
            raise SourceError(
                "Mistral's lifecycle table names models absent from its data: "
                + ", ".join(sorted(missing))
            )
        for slug, row in lifecycle.items():
            entry = by_slug[slug]
            entry["deprecated_at"] = entry["deprecated_at"] or row["deprecated_at"]
            entry["retired_at"] = entry["retired_at"] or row["retired_at"]
            entry["replacement"] = row["replacement"]
            entry["notice_ids"] = row["api_ids"] or list(
                entry["identifiers"]["apiNames"]
            )
        self.entries = entries
        self.by_slug = by_slug
        self._by_name: dict[str, dict[str, Any]] = {}
        for entry in entries:
            name = normalize_model(entry["name"])
            if not name:
                continue
            prior = self._by_name.get(name)
            if prior is not None and prior["slug"] != entry["slug"]:
                raise SourceError(
                    "Mistral's model data publishes ambiguous names: "
                    + entry["name"]
                )
            self._by_name[name] = entry
        if not any(entry["identifiers"]["apiNames"] for entry in entries):
            raise SourceError("Mistral model data published no readable API identifiers")

    def current_entries(self) -> list[dict[str, Any]]:
        return [
            entry for entry in self.entries if entry["status"] in CURRENT_STATUSES
        ]

    def for_api(self, model_id: str) -> dict[str, Any] | None:
        key = normalize_model(model_id)
        matches = [
            entry
            for entry in self.entries
            if key in {
                normalize_model(name) for name in entry["identifiers"]["apiNames"]
            }
        ]
        current = [
            entry for entry in matches if entry["status"] in CURRENT_STATUSES
        ]
        candidates = current or matches
        if len(candidates) > 1:
            raise SourceError(
                "Mistral's documentation names multiple revisions for API identifier "
                + model_id
            )
        return candidates[0] if candidates else None

    def entry_for_name(self, display_name: str) -> dict[str, Any] | None:
        return self._by_name.get(normalize_model(model_label(display_name)))


def read_catalogue(client: Any) -> MistralCatalogue:
    """Reuse parsed data only within the client's run, never across fresh scans."""
    catalogue = getattr(client, "_mistral_catalogue", None)
    if catalogue is None:
        catalogue = MistralCatalogue(client)
        client._mistral_catalogue = catalogue
    return catalogue


def model_url(entry: dict[str, Any]) -> str:
    return f"{MISTRAL_MODELS_URL}/{entry['slug']}"


def model_label(value: str) -> str:
    return clean_text(value.split("↗", 1)[0])
