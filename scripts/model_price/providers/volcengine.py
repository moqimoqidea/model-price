"""Volcengine Ark (方舟) pricing, read from its official Markdown document.

The documentation API returns the page both as structured Slate JSON and as the
Markdown its "复制markdown" button produces. The Markdown is parsed because it is
the vendor's own table rendering: it keeps one header row per table, so the
shared table reader aligns columns without extra work.

Ark prices video, image, and 3D generation beside its language models, and states
several tiers inside one cell. Neither is special-cased here: a column is read
when its cells publish amounts, and the scope a cell grouped a rate under is kept
as that rate's condition.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .base import TabularPricingAdapter
from ..errors import SourceError
from ..models import normalize_model
from ..parsing import headed_document_tables, markdown_link_text
from ..text import clean_text

VOLCENGINE_PAGE_URL = "https://docs.volcengine.com/docs/ark/model-pricing?lang=zh"
VOLCENGINE_DOC_API = (
    "https://docs.volcengine.com/api/doc/getDocDetail"
    "?DocumentID=1544106&LibraryID=82379&lang=zh"
)
# The price page names a model family (DeepSeek-V4.1-Flash); the model-list page
# publishes the literal API IDs (deepseek-v4-1-flash-1214-261214), so both pages
# are read and joined by their normalized names.
VOLCENGINE_LIST_URL = "https://docs.volcengine.com/docs/zh/ark/model-list.md"
_MODEL_LIST_HEADER = "模型 id"
_CJK_VARIANT_SUFFIXES = (
    ("经济版", "-economy"),
    ("正式版", "-ga"),
    ("预览版", "-preview"),
)
_LIFECYCLE_SUFFIX_RE = re.compile(r"-(?:preview|ga)$")
# Version/date tokens in Ark IDs are bare 4- or 6-digit segments (-1214-261214);
# semantic version numbers in names stay separate tokens (2-0, 4-1, 1-0).
_VERSION_TOKEN_LENGTH = 4


def volc_model_key(value: str) -> str:
    """Normalize an Ark model name/ID for joining the price and model-list pages."""
    text = clean_text(value)
    for label, suffix in _CJK_VARIANT_SUFFIXES:
        text = text.replace(label, suffix)
    key = normalize_model(text).replace(".", "-")
    return re.sub(r"-+", "-", key).strip("-")


def volc_model_list_key(model_id: str) -> str:
    """Key a literal Ark model ID without its trailing date/version stamps."""
    tokens = volc_model_key(model_id).split("-")
    kept = [
        token
        for token in tokens
        if not (token.isdigit() and len(token) >= _VERSION_TOKEN_LENGTH)
    ]
    return "-".join(kept)


def _without_lifecycle_suffix(key: str) -> str:
    return _LIFECYCLE_SUFFIX_RE.sub("", key)


def volc_offer_name(headings: list[str]) -> str:
    title = " / ".join(headings)
    if "低延迟" in title:
        return "online_low_latency"
    if "批量推理" in title:
        return "batch"
    if "TPM" in title:
        return "tpm_package"
    return "online_standard"


class VolcengineAdapter(TabularPricingAdapter):
    provider_id = "volcengine"
    provider_name = "火山引擎方舟"
    source_url = VOLCENGINE_PAGE_URL
    source_kind = "official_markdown"
    catalog_url = VOLCENGINE_PAGE_URL
    currency = "CNY"
    region = "中国区"
    delivery_mode = "platform_hosted"
    # Context tiers repeat a model across rows with the model cell left empty.
    carry_forward_model = True
    # The Ark document states the peak/off-peak window for its Flash model in a
    # note above the table, naming the model in the note itself.
    publishes_time_bands = True
    catalog_url = VOLCENGINE_LIST_URL

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.source_updated_at: str | None = None
        self._document: str | None = None
        self._model_list_ids: list[str] | None = None
        self._catalogue_rows: list[dict[str, Any]] | None = None

    def document_text(self) -> str:
        if self._document is None:
            payload = json.loads(self.document(VOLCENGINE_DOC_API))
            try:
                result = payload["Result"]
                document = result["MDContent"]
                updated_at = result.get("UpdatedTime")
            except (KeyError, TypeError) as exc:
                raise SourceError("unexpected Volcengine document response") from exc
            if not document.strip():
                raise SourceError("Volcengine document published no Markdown")
            self.source_updated_at = updated_at
            self._document = document
        return self._document

    def model_list_document(self) -> str:
        document = self.document(VOLCENGINE_LIST_URL)
        if not isinstance(document, str) or not document.strip():
            raise SourceError("Volcengine model list published no Markdown")
        return document.lstrip("\ufeff")

    def model_list_ids(self) -> list[str]:
        """Read every literal model ID the model-list tables publish, once."""
        if self._model_list_ids is not None:
            return self._model_list_ids
        ids: list[str] = []
        for _headings, table in headed_document_tables(self.model_list_document()):
            if len(table) < 2:
                continue
            headers = [clean_text(cell) for cell in table[0]]
            column = next(
                (
                    index
                    for index, header in enumerate(headers)
                    if _MODEL_LIST_HEADER in header.lower()
                ),
                None,
            )
            if column is None:
                continue
            for cells in table[1:]:
                if column >= len(cells):
                    continue
                raw = cells[column]
                match = re.match(r"\s*\[([^\]]+)\]\(", raw)
                value = clean_text(
                    match.group(1) if match else markdown_link_text(raw)
                )
                if value and value not in ids:
                    ids.append(value)
        if not ids:
            raise SourceError("Volcengine model list published no readable model IDs")
        self._model_list_ids = ids
        return ids

    def _priced_rows_by_key(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in super()._rows():
            key = volc_model_key(row["model_id"])
            grouped.setdefault(key, []).append(row)
        return grouped

    def _rows(self) -> list[dict[str, Any]]:
        if self._catalogue_rows is not None:
            return self._catalogue_rows
        priced = self._priced_rows_by_key()
        model_ids = self.model_list_ids()
        list_keys = {model_id: volc_model_list_key(model_id) for model_id in model_ids}
        assignment: dict[str, list[str]] = {}
        assigned_ids: set[str] = set()
        for pricing_key in priced:
            exact = [
                model_id
                for model_id in model_ids
                if list_keys[model_id] == pricing_key
            ]
            if exact:
                assignment[pricing_key] = exact
                assigned_ids.update(exact)
        for pricing_key in priced:
            if pricing_key in assignment:
                continue
            loose = [
                model_id
                for model_id in model_ids
                if model_id not in assigned_ids
                and _without_lifecycle_suffix(list_keys[model_id])
                == _without_lifecycle_suffix(pricing_key)
            ]
            if loose:
                assignment[pricing_key] = loose
                assigned_ids.update(loose)
        matched_key_by_id = {
            model_id: pricing_key
            for pricing_key, model_ids_for_key in assignment.items()
            for model_id in model_ids_for_key
        }
        rows: list[dict[str, Any]] = []
        for model_id in model_ids:
            pricing_key = matched_key_by_id.get(model_id)
            matched_rows = priced.get(pricing_key, []) if pricing_key else []
            if matched_rows:
                for row in matched_rows:
                    rows.append(
                        {
                            **row,
                            "model_id": model_id,
                            "display_name": row["display_name"],
                            "_pricing_key": pricing_key,
                        }
                    )
                continue
            rows.append(
                {
                    "model_id": model_id,
                    "display_name": model_id,
                    "offer_name": "",
                    "conditions": {},
                    "prices": [],
                    "source_url": VOLCENGINE_LIST_URL,
                    "_pricing_key": None,
                }
            )
        self._catalogue_rows = rows
        return rows

    def query(self, model: str) -> list[dict[str, Any]]:
        key = normalize_model(model)
        grouped = self._rows_by_model()
        rows = grouped.get(key)
        if rows:
            return [self._record_for(rows)]
        requested = volc_model_key(model)
        matched = [
            model_id
            for model_id, rows_for_id in grouped.items()
            if any(
                row.get("_pricing_key") == requested for row in rows_for_id
            )
        ]
        return [self._record_for(grouped[model_id]) for model_id in sorted(matched)]

    def search(self, model: str, *, exact: bool = False) -> list[dict[str, Any]]:
        if exact:
            return self.query(model)
        records = super().search(model, exact=False)
        seen = {normalize_model(record["model_id"]) for record in records}
        for record in self.query(model):
            model_key = normalize_model(record["model_id"])
            if model_key not in seen:
                records.append(record)
                seen.add(model_key)
        return records

    def price_kind(self, header: str) -> str | None:
        """Keep speech apart from text: Ark bills the two at different rates."""
        kind = super().price_kind(header)
        compact = clean_text(header).replace(" ", "")
        if kind in ("input", "cache_hit") and "音频" in compact and "非音频" not in compact:
            return f"audio_{kind}"
        return kind

    def offer_name(self, headings: list[str]) -> str:
        return volc_offer_name(headings)

    def model_conditions(self, display_name: str) -> dict[str, Any]:
        return {"release_stage": "preview" if "预览版" in display_name else "stable"}

    def record_extras(self) -> dict[str, Any]:
        return {
            "source_api": VOLCENGINE_DOC_API,
            "source_updated_at": self.source_updated_at,
        }
