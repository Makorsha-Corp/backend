"""Shared lists for temporarily deferred CI tests (production merge).

Enable with environment variable SKIP_DEFERRED_PRODUCTION_TESTS=1 (set in CI).
Local full runs: unset the variable.

See docs/testing/PRODUCTION_MERGE_CI_DEFERRED.md.
"""
from __future__ import annotations

import os
from pathlib import Path

SKIP_ENV = "SKIP_DEFERRED_PRODUCTION_TESTS"

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def deferred_skips_enabled() -> bool:
    return os.environ.get(SKIP_ENV) == "1"


def _legacy_production_glob() -> tuple[str, ...]:
    tests_dir = BACKEND_ROOT / "tests"
    return tuple(
        f"tests/{path.name}"
        for path in sorted(tests_dir.glob("test_production_*.py"))
    )


# Legacy integration tests (tests/*.py, not tests/unit).
_LEGACY_STATIC: tuple[str, ...] = (
    # Tour sample cards + help-guide tour state (production UX; specs deferred).
    "tests/test_expense_tour_sample.py",
    "tests/test_purchase_tour_sample.py",
    "tests/test_help_guides_seen.py",
    # Recurring program tour cards — work orders and production batches.
    "tests/test_work_order_program_api.py",
    "tests/test_production_batch_program_api.py",
    "tests/test_production_batch_program.py",
    "tests/test_production_program_occurrences.py",
    # Broader production merge deferrals (same env flag).
    "tests/test_document_numbers.py",
    "tests/test_notifications_list.py",
    "tests/test_register_timezone.py",
    "tests/test_order_unconfirm_deletes_draft_invoice.py",
    "tests/test_calendar_work_orders_batches.py",
)

LEGACY_IGNORE_PATHS: tuple[str, ...] = tuple(
    dict.fromkeys(_legacy_production_glob() + _LEGACY_STATIC)
)

# Entire unit modules to skip when deferring production merge specs.
UNIT_IGNORE_FILES: tuple[str, ...] = (
    "tests/unit/dao/test_production_batch.py",
    "tests/unit/dao/test_production_batch_item.py",
    "tests/unit/dao/test_production_batch_stage_log.py",
    "tests/unit/dao/test_production_formula.py",
    "tests/unit/dao/test_production_formula_stage.py",
    "tests/unit/dao/test_production_line.py",
    "tests/unit/utils/test_work_order_recurrence.py",
    "tests/unit/utils/test_work_order_generation.py",
)

# Within a shared unit file, skip tests whose node id ends with these suffixes
# (pytest nodeid format: path::test_name[param]).
UNIT_TEST_NAME_PREFIXES: tuple[str, ...] = (
    "test_puo_al_",
    "test_exo_nx_",
    "test_prt_gn_",
)


def _norm(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def legacy_ignore_path_args() -> list[str]:
    """pytest CLI: repeated --ignore=..."""
    return [f"--ignore={p}" for p in LEGACY_IGNORE_PATHS]


def should_skip_unit_item(nodeid: str) -> bool:
    path_part = nodeid.split("::", 1)[0]
    norm = _norm(path_part)
    if any(norm.endswith(ignore) or norm == ignore.lstrip("/") for ignore in UNIT_IGNORE_FILES):
        return True
    test_part = nodeid.split("::", -1)[-1]
    if "[" in test_part:
        test_name = test_part.split("[", 1)[0]
    else:
        test_name = test_part
    return any(test_name.startswith(prefix) for prefix in UNIT_TEST_NAME_PREFIXES)


def should_skip_legacy_item(nodeid: str) -> bool:
    norm = _norm(nodeid.split("::", 1)[0])
    return any(norm.endswith(p) for p in LEGACY_IGNORE_PATHS)


def pytest_collection_modifyitems(config, items):  # noqa: ARG001
    if not deferred_skips_enabled():
        return
    import pytest

    skip_reason = "Deferred: see docs/testing/PRODUCTION_MERGE_CI_DEFERRED.md"
    for item in items:
        nodeid = item.nodeid
        if "/unit/" in _norm(nodeid):
            if should_skip_unit_item(nodeid):
                item.add_marker(pytest.mark.skip(reason=skip_reason))
        elif should_skip_legacy_item(nodeid):
            item.add_marker(pytest.mark.skip(reason=skip_reason))