"""Errors raised by price sources and by the skill self-updater."""

from __future__ import annotations

import logging
from pathlib import Path

from .privacy import safe_diagnostic

_LOGGER = logging.getLogger("model_price.errors")


def configure_error_log(directory: Path) -> None:
    """Keep full unexpected tracebacks in a local log, out of public reports."""
    if _LOGGER.handlers:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(directory / "errors.log", encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.setLevel(logging.DEBUG)
    _LOGGER.addHandler(handler)
    _LOGGER.setLevel(logging.DEBUG)
    _LOGGER.propagate = False


class _PublicDiagnosticError(RuntimeError):
    """Error text is safe to reuse in a report, not an unfiltered transport log."""

    def __init__(self, message: str) -> None:
        super().__init__(safe_diagnostic(message))


class SourceError(_PublicDiagnosticError):
    """A provider's official source could not be fetched or parsed."""


def diagnostic_error(
    exc: BaseException, *, provider: str | None = None, stage: str = "source"
) -> str:
    """Describe a failed read without exposing parser internals in the report.

    Expected source failures already carry an actionable message and are kept
    verbatim. Unexpected implementation exceptions are logged with their
    traceback locally and reduced to a stable statement that the official
    document shape changed or was malformed.
    """
    if isinstance(exc, SourceError):
        return str(exc)
    _LOGGER.debug(
        "unexpected %s error for %s", stage, provider or "provider", exc_info=exc
    )
    subject = f"{provider} " if provider else ""
    return safe_diagnostic(
        f"{subject}{stage} could not be parsed: the official document "
        "structure changed or contains unexpected data"
    )


class RequestBudgetExceeded(SourceError):
    """The run's per-host request budget stopped a read before it was attempted."""


class HttpSourceError(SourceError):
    """Keep HTTP routing facts without making callers parse diagnostic prose."""

    def __init__(
        self,
        message: str,
        *,
        url: str,
        status: int,
        verification: str | None = None,
    ) -> None:
        super().__init__(message)
        self.url = safe_diagnostic(url)
        self.status = status
        self.verification = verification


class SkillUpdateError(_PublicDiagnosticError):
    """The skill could not be fast-forwarded from its Git upstream."""
