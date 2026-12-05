# Deferred CI tests (production merge)

Temporary skips while **Production-Backend** behavior is authoritative and pre-merge specs are not updated yet.

**Enable in CI:** `SKIP_DEFERRED_PRODUCTION_TESTS=1`  
**Run everything locally:** unset that variable.

**Remove:** when new specs/tests exist for the deferred areas (or when old specs are retired).

---

## Tour cards and program tours (explicit owner request)

Help-guide **tour cards** (snapshot/scene copy) and **recurring program** tour samples are not contract-tested in CI for now.

| Layer | What is skipped | Why |
|-------|-----------------|-----|
| Frontend | `src/features/helpGuides/**/*.test.ts` | Tour card / scene builders change with product tours (purchase, expense, work, production, etc.) |
| Backend legacy | `test_*tour_sample*.py`, `test_help_guides_seen.py` | Tour sample entities + seen-tour persistence |
| Backend legacy | `test_work_order_program_api.py`, `test_production_batch_program*.py`, `test_production_program_occurrences.py` | Program list/detail tour cards and recurrence APIs |

---

## Other deferred legacy files

Same flag + `tests/deferred_ci.py` `LEGACY_IGNORE_PATHS`:

- Document numbers contract (`test_document_numbers.py`)
- Notifications list needing Postgres (`test_notifications_list.py`)
- Stale mocks (`test_register_timezone.py`, `test_order_unconfirm_deletes_draft_invoice.py`)

---

## Deferred unit modules

Whole files skipped when the env flag is set (see `UNIT_IGNORE_FILES` in `tests/deferred_ci.py`):

- Production DAO pipeline (`test_production_batch*.py`, `test_production_formula*.py`, `test_production_line.py`)
- Work-order program/recurrence utils (`test_work_order_recurrence.py`, `test_work_order_generation.py`)

Partial prefixes inside shared files: `test_puo_al_*`, `test_exo_nx_*`, `test_prt_gn_*` (workspace document numbers vs old BUG xfails).

---

## Frontend Vitest

`vite.config.ts` excludes `src/features/helpGuides/**/*.test.ts` until tour/program card tests are rewritten.

---

## Not deferred

- **Migrations** CI job (empty DB → `alembic upgrade head`)
- Main-scope unit tests (orders, inventory, items, auth, …) — fix real regressions there