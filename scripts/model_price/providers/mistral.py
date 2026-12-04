"""Preserve Mistral's published API identities, units, and pricing controls.

The price page renders the standard table. Its own client publishes the batch,
priority, and regional multipliers; those alternatives stay separate offers.
Models listed without rates stay unpriced even when an older detail has figures.
"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from ..core import HttpClient
from ..errors import SourceError
from ..mistral_catalogue import (
    MISTRAL_MODELS_URL,
    MISTRAL_PRICING_URL,
    discover_bundle,
    model_label,
    read_catalogue,
)
from ..models import model_matches, normalize_model
from ..parsing import CellRate
from ..pricing import is_free_amount, is_free_statement
from .base import TabularPricingAdapter

# The pricing view publishes its mode map as a literal list, e.g.
# ["batch",{label:"Batch",tooltip:"…",multiplier:.5}].
MODE_FACTOR_RE = re.compile(
    r'\[\s*"(?P<mode>\w+)"\s*,\s*\{\s*label:"[^"]*"\s*,\s*'
    r'tooltip:"[^"]*"\s*,\s*multiplier:\s*(?P<factor>\d*\.?\d+)'
)
# The page states the regional upcharge in its own switch label.
REGIONAL_PERCENT_RE = re.compile(
    r"Regional inference\s*\(\+(?P<percent>\d+(?:\.\d+)?)%\)"
)
# Priority is a premium over list pricing. The page composes that premium with
# the regional upcharge additively (1.75 + 0.1), as its previous billing control
# did; batch composes multiplicatively (0.5 × 1.1).
ADDITIVE_MODE = "priority"
PRICE_ANNOTATION_RE = re.compile(r"(?:Original|Sale) price:\s*", re.I)
# The page also sells voice agents by the minute. Those rows name that product's
# usage tiers ("Larger models") rather than API model IDs, so the section never
# joins the model catalogue.
NON_MODEL_SECTIONS = frozenset({"voice agents"})


def pricing_factors(bundle: str) -> tuple[list[tuple[str, Decimal]], Decimal]:
    """Read only multipliers actually published by the page's pricing controls."""
    modes = [
        (match["mode"], Decimal(match["factor"]))
        for match in MODE_FACTOR_RE.finditer(bundle)
    ]
    region = REGIONAL_PERCENT_RE.search(bundle)
    if dict(modes).get("standard") != 1 or region is None:
        raise SourceError("Mistral pricing controls published no readable billing factors")
    if (
        len({name for name, _ in modes}) != len(modes)
        or any(factor <= 0 for _, factor in modes)
    ):
        raise SourceError("Mistral pricing controls published inconsistent billing factors")
    return modes, 1 + Decimal(region["percent"]) / 100


def additive_modes(
    modes: list[tuple[str, Decimal]]
) -> dict[str, Decimal]:
    """Modes the page bills as a premium over list price, not a multiplier of it."""
    return {mode: factor for mode, factor in modes if mode == ADDITIVE_MODE}


def combined_factor(
    mode: str, base: Decimal, regional: Decimal, additive: dict[str, Decimal]
) -> Decimal:
    """Apply the page's own composition rule for one mode under regional rates."""
    if regional == 1:
        return base
    if mode in additive:
        return additive[mode] + (regional - 1)
    return base * regional


def _publishes_pricing_factors(bundle: str) -> bool:
    """Whether a script carries the page's billing-mode multipliers."""
    try:
        pricing_factors(bundle)
    except SourceError:
        return False
    return True


def scaled_price(price: dict[str, Any], factor: Decimal) -> dict[str, Any]:
    """Apply the official control's arithmetic, keeping sale and list prices apart."""
    result = dict(price)
    if factor != 1:
        for key in ("amount", "list_amount"):
            if result.get(key) is not None:
                amount = (Decimal(result[key]) * factor).quantize(
                    Decimal("0.00001"), rounding=ROUND_HALF_UP
                )
                result[key] = format(amount.normalize(), "f")
        if not is_free_amount(price.get("amount")):
            result.pop("display", None)
    return result


class MistralAdapter(TabularPricingAdapter):
    provider_id = "mistral"
    provider_name = "Mistral AI"
    source_url = MISTRAL_PRICING_URL
    catalog_url = MISTRAL_MODELS_URL
    source_kind = "official_html"
    currency = "USD"
    region = "全球"

    def __init__(self, client: HttpClient) -> None:
        super().__init__(client)
        self._factors: tuple[list[tuple[str, Decimal]], Decimal] | None = None
        self._additive_modes: dict[str, Decimal] = {}

    def includes_table(self, headings: list[str]) -> bool:
        """Exclude sections that price another product rather than the API."""
        return not NON_MODEL_SECTIONS.intersection(
            heading.casefold() for heading in headings
        )

    def model_variants(self, display_name: str, note: str = "") -> list[str]:
        entry = read_catalogue(self.client).entry_for_name(model_label(display_name))
        if entry is None:
            raise SourceError(
                "Mistral price row has no unique documented API identity: "
                + display_name
            )
        # The price page also links self-hosted and open-weight models, which the
        # model data publishes without an API name. They are not API offers, and
        # the catalogue already keeps them out of its API inventory.
        if not entry["identifiers"]["apiNames"]:
            return []
        # One model owns one record.  The catalogue's aliases travel on that
        # record and are matched by query/search, never by a second price row.
        return [entry["identifiers"]["apiNames"][0]]

    def cell_rates(self, cell: str, header: str) -> list[CellRate]:
        # Accessible Original/Sale prefixes sit inside the HTML's del/ins tags.
        # They label price terms, rather than naming two independent rate scopes.
        normalized = PRICE_ANNOTATION_RE.sub("", cell).replace("~~", " ~~ ")
        rates = super().cell_rates(normalized, header)
        # The free moderation row names no meter in its mixed-unit table.
        # Keep that absence rather than inventing a per-token charge.
        if is_free_statement(cell):
            return [rate._replace(unit_phrase="provider_defined") for rate in rates]
        return rates

    def price_unit(self, header: str, cell_unit: str = "") -> str:
        if cell_unit == "provider_defined":
            return cell_unit
        return super().price_unit(header, cell_unit)

    def offer_name(self, headings: list[str]) -> str:
        return "standard"

    def heading_conditions(self, headings: list[str]) -> dict[str, Any]:
        return {"service_tier": "standard"}

    def _document_rows(self, text: str, source_url: str) -> list[dict[str, Any]]:
        rows = super()._document_rows(text, source_url)
        if not rows:
            raise SourceError("Mistral's official pricing table was not found")
        known = {row["model_id"] for row in rows}
        for entry in read_catalogue(self.client).current_entries():
            api_names = entry["identifiers"]["apiNames"]
            if not api_names:
                continue
            model_id = api_names[0]
            if normalize_model(model_id) not in known:
                rows.append(
                    {
                        "model_id": model_id,
                        "display_name": entry["name"],
                        "offer_name": "standard",
                        "conditions": {},
                        "prices": [],
                        "source_url": self.catalog_url,
                    }
                )
                known.add(normalize_model(model_id))
        return rows

    def _published_factors(self) -> tuple[list[tuple[str, Decimal]], Decimal]:
        """Read the page's billing controls from whichever script publishes them."""
        _, bundle = discover_bundle(
            self.client,
            self.document_text(),
            _publishes_pricing_factors,
            "Mistral documentation's pricing controls were not found",
        )
        modes, regional = pricing_factors(bundle)
        self._additive_modes = additive_modes(modes)
        return modes, regional

    def _record_for(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        record = super()._record_for(rows)
        entry = read_catalogue(self.client).for_api(record["model_id"])
        if entry is None:
            raise SourceError("Mistral price identity is absent from the official model data")
        record["display_name"] = entry["name"]
        record["model_aliases"] = list(
            dict.fromkeys(entry["identifiers"]["apiNames"])
        )
        if "third-party" in (entry.get("tags") or []):
            record["delivery_mode"] = "third_party_hosted"
        if not record["offers"]:
            return record
        if self._factors is None:
            self._factors = self._published_factors()
        modes, regional_factor = self._factors
        additive = self._additive_modes
        record["offers"] = [
            {
                "name": mode,
                "conditions": {
                    **offer["conditions"],
                    "service_tier": mode,
                    "inference_scope": "regional" if regional else "default",
                },
                "prices": [
                    scaled_price(
                        price,
                        combined_factor(
                            mode,
                            factor,
                            regional_factor if regional else Decimal(1),
                            additive,
                        ),
                    )
                    for price in offer["prices"]
                ],
            }
            for regional in (False, True)
            for mode, factor in modes
            for offer in record["offers"]
        ]
        return record

    def list_models(self, prefix: str = "") -> list[str]:
        """List every published API id, including each alias of one model."""
        names = {
            name
            for entry in read_catalogue(self.client).current_entries()
            for name in entry["identifiers"]["apiNames"]
        }
        if prefix:
            key = normalize_model(prefix)
            names = {name for name in names if normalize_model(name).startswith(key)}
        return sorted(names, key=str.lower)

    def query(self, model: str) -> list[dict[str, Any]]:
        """Match either the record's canonical id or any documented alias."""
        key = normalize_model(model)
        return [
            record
            for record in self.catalog_records()
            if key
            in {
                normalize_model(record["model_id"]),
                *map(normalize_model, record.get("model_aliases") or []),
            }
        ]

    def search(self, model: str, *, exact: bool = False) -> list[dict[str, Any]]:
        """One record per catalogue model, even when several aliases match.

        ``--exact`` still means an official API id: a display name is family
        matching and must not make an exact lookup answer.
        """
        records = []
        for record in self.catalog_records():
            matches = any(
                model_matches(model, alias, exact=exact)
                for alias in record.get("model_aliases") or []
            )
            if not matches and not exact:
                matches = model_matches(model, record.get("display_name", ""))
            if matches:
                records.append(record)
        return records
