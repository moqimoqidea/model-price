#!/usr/bin/env python3
"""Audit every price source's live contract and coverage without writing state.

The audit reads each registered public price source afresh and reports whether
the document still parses into a catalogue with priced offers. It never writes
cache or snapshot baselines, so it can run on a schedule as an early warning for
official page changes before a daily report is produced.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from model_price.core import now_iso
from model_price.documents import DocumentClient
from model_price.errors import diagnostic_error
from model_price.providers import ALL_PROVIDERS
from model_price.snapshots import build_snapshot

PROVIDERS = {provider.provider_id: provider for provider in ALL_PROVIDERS}


def audit_adapter(adapter: Any, captured_at: str | None = None) -> dict[str, Any]:
    """Read one adapter and report parse coverage without touching archives."""
    moment = captured_at or now_iso()
    report: dict[str, Any] = {
        "provider": {"id": adapter.provider_id, "name": adapter.provider_name},
        "source_url": adapter.source_url,
        "catalog_url": getattr(adapter, "catalog_url", None) or adapter.source_url,
        "source_kind": adapter.source_kind,
    }
    try:
        records = adapter.catalog_records()
        snapshot = build_snapshot(adapter, records, moment)
    except Exception as exc:
        return {
            **report,
            "status": "source_error",
            "error": diagnostic_error(
                exc, provider=adapter.provider_name, stage="price catalogue"
            ),
        }
    stats = snapshot.get("parse_stats") or {}
    model_count = stats.get("model_count", len(snapshot.get("models") or {}))
    priced_count = stats.get("priced_model_count", 0)
    report.update(
        {
            "model_count": model_count,
            "priced_model_count": priced_count,
            "offer_count": stats.get("offer_count", 0),
            "price_count": stats.get("price_count", 0),
        }
    )
    if not model_count:
        return {
            **report,
            "status": "empty_scan",
            "error": "the source published no model",
        }
    if not priced_count:
        return {
            **report,
            "status": "suspicious",
            "error": "models were listed but no priced offers were parsed",
        }
    return {**report, "status": "ok"}


def audit_provider(
    provider_id: str, client: Any, captured_at: str | None = None
) -> dict[str, Any]:
    """Instantiate one registered adapter and audit its live contract."""
    return audit_adapter(PROVIDERS[provider_id](client), captured_at)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit registered public price sources for parse contract drift"
    )
    parser.add_argument(
        "--provider",
        action="append",
        choices=tuple(PROVIDERS),
        help="audit one provider; repeat to select several (default: all registered providers)",
    )
    parser.add_argument("--timeout", type=int, default=30)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    client = DocumentClient(args.timeout)
    selected = list(dict.fromkeys(args.provider or PROVIDERS))
    reports = [audit_provider(provider_id, client) for provider_id in selected]
    print(
        json.dumps(
            {
                "checked_at": now_iso(),
                "status": (
                    "ok"
                    if all(report["status"] == "ok" for report in reports)
                    else "attention_required"
                ),
                "providers": reports,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(any(report["status"] != "ok" for report in reports))


if __name__ == "__main__":
    raise SystemExit(main())
