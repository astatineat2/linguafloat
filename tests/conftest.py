"""Pytest configuration and strict corpus gate for LinguaFloat."""
from __future__ import annotations

import os
import re
import pytest


CORPUS_SKIP_PATTERNS = (
    re.compile(r"LINGUAFLOAT_TEST_[A-Z0-9_]*(?:PDF|EVIDENCE|CORPUS)", re.I),
    re.compile(r"WALNUT_SOURCE_PDF|NATURE_GRAPHIC_PDF|LINGUAFLOAT_SPIN_PDF", re.I),
    re.compile(r"frozen QA corpus|local source-PDF|reference paint fixture", re.I),
    re.compile(r"local licensed.*(?:pdf|corpus|fixture|paper|sample)", re.I),
    re.compile(r"Local navigation source unavailable", re.I),
)


def is_corpus_skip_reason(reason: str) -> bool:
    return any(pattern.search(reason) for pattern in CORPUS_SKIP_PATTERNS)


def pytest_addoption(parser):
    parser.addoption(
        "--strict-corpus",
        action="store_true",
        default=False,
        help=(
            "Fail instead of silently skipping when local PDF/corpus acceptance fixtures are missing "
            "(also enabled by LINGUAFLOAT_STRICT_CORPUS=1)."
        ),
    )


def _strict_corpus_enabled(config) -> bool:
    if config.getoption("--strict-corpus", default=False):
        return True
    return os.environ.get("LINGUAFLOAT_STRICT_CORPUS", "").strip().lower() in {"1", "true", "yes", "on"}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not report.skipped or getattr(report, "wasxfail", None) or not _strict_corpus_enabled(item.config):
        return
    if isinstance(report.longrepr, tuple) and len(report.longrepr) >= 3:
        reason = str(report.longrepr[2])
    else:
        reason = str(report.longrepr or "")
    if is_corpus_skip_reason(reason):
        report.outcome = "failed"
        report.longrepr = (
            f"[strict-corpus] Test skipped due to missing PDF/corpus fixture instead of passing:\n"
            f"  nodeid: {item.nodeid}\n"
            f"  reason: {reason}\n"
            f"  hint: provide the required local corpus/env vars or run without --strict-corpus."
        )
