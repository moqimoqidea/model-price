"""Offline checks for the read-only public price-source contract audit."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from audit_sources import audit_adapter
from model_price.errors import SourceError, diagnostic_error
from model_price.pricing import make_record, price_item


def priced_record() -> dict:
    return make_record(
        "fake",
        "假渠道",
        "m1",
        "M1",
        "中国区",
        [
            {
                "name": "standard",
                "conditions": {},
                "prices": [
                    price_item("input", "输入", "1", "CNY_per_million_tokens")
                ],
            }
        ],
        "https://example.test/fake",
        "test",
        "2026-12-17T00:00:00+08:00",
    )


def unpriced_record() -> dict:
    return make_record(
        "fake",
        "假渠道",
        "m1",
        "M1",
        "中国区",
        [],
        "https://example.test/fake",
        "test",
        "2026-12-17T00:00:00+08:00",
    )


class FakeAdapter:
    provider_id = "fake"
    provider_name = "假渠道"
    source_url = "https://example.test/fake"
    source_kind = "test"

    def __init__(self, records=(), error=None):
        self.records = list(records)
        self.error = error

    def catalog_records(self):
        if self.error:
            raise self.error
        return list(self.records)


class AuditSourcesTests(unittest.TestCase):
    def test_a_priced_catalogue_passes_the_contract_audit(self):
        report = audit_adapter(
            FakeAdapter([priced_record()]), "2026-12-17T10:00:00+08:00"
        )
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["model_count"], 1)
        self.assertEqual(report["priced_model_count"], 1)
        self.assertEqual(report["offer_count"], 1)
        self.assertEqual(report["price_count"], 1)

    def test_models_without_any_priced_offer_are_suspicious(self):
        report = audit_adapter(
            FakeAdapter([unpriced_record()]), "2026-12-17T10:00:00+08:00"
        )
        self.assertEqual(report["status"], "suspicious")
        self.assertEqual(report["model_count"], 1)
        self.assertEqual(report["priced_model_count"], 0)
        self.assertIn("no priced offers", report["error"])

    def test_an_empty_catalogue_is_an_empty_scan(self):
        report = audit_adapter(FakeAdapter([]), "2026-12-17T10:00:00+08:00")
        self.assertEqual(report["status"], "empty_scan")

    def test_an_unexpected_parser_error_hides_internal_text(self):
        report = audit_adapter(
            FakeAdapter(
                error=TypeError("list indices must be integers or slices, not NoneType")
            ),
            "2026-12-17T10:00:00+08:00",
        )
        self.assertEqual(report["status"], "source_error")
        self.assertIn("price catalogue could not be parsed", report["error"])
        self.assertNotIn("list indices", report["error"])
        self.assertNotIn("NoneType", report["error"])

    def test_an_explicit_source_error_message_is_preserved(self):
        report = audit_adapter(
            FakeAdapter(error=SourceError("official pricing table was not found"))
        )
        self.assertEqual(report["status"], "source_error")
        self.assertEqual(
            report["error"], "official pricing table was not found"
        )

    def test_diagnostic_error_names_the_stage_and_provider(self):
        message = diagnostic_error(
            ValueError("internal detail"), provider="示例", stage="price catalogue"
        )
        self.assertIn("示例 price catalogue could not be parsed", message)
        self.assertNotIn("internal detail", message)


if __name__ == "__main__":
    unittest.main()
