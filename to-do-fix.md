# Sanity-test repair log

Audit date: 2026-07-22  
Scope: `backend/app`, `backend/scripts`, `backend/tests`, Alembic migrations, OpenAPI exports, packaging, Docker build/runtime, and PostgreSQL-backed integration tests.

## Summary

The application behavior is healthy under the available automated coverage: all 398 tests pass under both local Python 3.12.13 and the production-image Python 3.14.6 runtime. The audit nevertheless found one database-upgrade integrity defect and two code-quality gate failures. It also exposed a portability problem in the test bootstrap.

## TODO-01 — Repair already-upgraded databases missing the screening-template foreign key

- **Priority:** High
- **Status:** Open
- **Affected constraint:** `fk_screening_current_published_version`
- **Affected column:** `screening_templates.current_published_version_id`
- **Current head:** `8b6f6a90c721`

### Evidence

The long-lived `health_platform_test` database is stamped at Alembic head, and `alembic upgrade head` completes, but schema drift detection fails:

```text
Detected added foreign key (current_published_version_id)(id) on table screening_templates
FAILED: New upgrade operations detected: [('add_fk', ... name='fk_screening_current_published_version' ...)]
```

The current migration file creates the constraint, and a brand-new isolated database upgraded from base passes `alembic check`. The same clean database also successfully downgrades to base and upgrades to head again. This means an environment that was already stamped with the revision can remain structurally stale—most likely because the revision was changed after being applied, or because its constraint was removed out of band. Re-running `upgrade head` cannot repair such an environment.

### Required fix

1. Add a new Alembic revision after `8b6f6a90c721`; do not depend on further edits to an already-applied revision.
2. In the upgrade, inspect the database and create `fk_screening_current_published_version` only when it is absent, so both stale and pristine environments are safe.
3. Give the new revision a reversible downgrade that removes only the constraint owned by that revision.
4. Run the verification commands below against both an existing upgraded database and a new empty database.

### Verification

```bash
DATABASE_URL="postgresql+asyncpg://..." .venv/bin/alembic upgrade head
DATABASE_URL="postgresql+asyncpg://..." .venv/bin/alembic check
```

Expected result: `No new upgrade operations detected.` on both databases.

## TODO-02 — Restore the configured Ruff lint gate

- **Priority:** Medium
- **Status:** Open
- **Reproduction:** `cd backend && .venv/bin/ruff check app scripts tests`
- **Observed result:** 1,941 violations

### Violation totals

| Rule | Count | Description |
|---|---:|---|
| `E501` | 1,683 | Line too long |
| `I001` | 128 | Unsorted/unformatted imports |
| `UP042` | 98 | String-enum modernization |
| `UP037` | 16 | Unnecessary quoted annotations |
| `F401` | 11 | Unused imports |
| `UP007` | 2 | Non-PEP-604 union annotations |
| `B011` | 1 | `assert False` is removed by `python -O` |
| `F841` | 1 | Assigned but unused local variable |
| `UP046` | 1 | Legacy generic class syntax |

The 13 most correctness-relevant findings (`F401`, `F841`, and `B011`) are:

```text
app/modules/appointments/application/checkin_service.py:14:65 F401
app/modules/appointments/application/reschedule_service.py:120:9 F841
app/modules/providers/application/location_service.py:11:8 F401
app/modules/providers/application/media_service.py:18:49 F401
app/modules/screening/api/result_routes.py:20:57 F401
app/modules/screening_runtime/api/deps.py:16:43 F401
app/modules/screening_runtime/application/submission_service.py:15:8 F401
tests/test_appointments_availability.py:10:5 F401
tests/test_appointments_reminders_waitlist.py:6:8 F401
tests/test_providers_creation.py:98:20 B011
tests/test_screening_provider_review_backoffice.py:10:5 F401
tests/test_screening_provider_review_backoffice.py:12:5 F401
tests/test_screening_runtime_assignment.py:8:8 F401
```

### Required fix

1. Remove the unused imports and unused `old_price` assignment; replace `assert False` with an explicit `AssertionError` path.
2. Apply Ruff's safe fixes for import ordering and supported upgrade rules.
3. Manually resolve the remaining line-length and enum/generic modernization findings without changing API behavior.
4. Re-run all tests after the bulk cleanup.

### Verification

```bash
.venv/bin/ruff check app scripts tests
.venv/bin/pytest -q
```

Expected result: both commands exit zero.

## TODO-03 — Restore formatter consistency

- **Priority:** Low
- **Status:** Open
- **Reproduction:** `cd backend && .venv/bin/ruff format --check app scripts tests`
- **Observed result:** 231 files would be reformatted; 130 files are already formatted.

### Required fix

Run Ruff formatting as a dedicated, reviewable change, then rerun lint and the complete database-backed test suite. Consider adding `ruff format --check` to CI so formatting drift is caught incrementally.

## TODO-04 — Make PostgreSQL test bootstrap fail once and explain the missing prerequisite

- **Priority:** Medium
- **Status:** Open
- **Affected code:** `backend/tests/conftest.py::_ensure_test_database_exists`

### Evidence

When PostgreSQL's `createdb` client was installed but not on `PATH`, the suite reported all 398 cases as setup errors with the same traceback:

```text
FileNotFoundError: [Errno 2] No such file or directory: 'createdb'
398 errors in 41.93s
```

Adding `/opt/homebrew/Cellar/libpq/18.4/bin` to `PATH` allowed the suite to run and pass. The README says PostgreSQL must be reachable but does not explicitly identify the PostgreSQL client tools as a test-runner prerequisite or provide a diagnostic command.

### Required fix

1. Check `shutil.which("createdb")` once before collecting/running database tests.
2. Abort the session with one actionable message when it is missing, including the required client package and a `PATH` example.
3. Document the prerequisite in the test section of `backend/README.md`.
4. Optionally replace the subprocess dependency with an admin connection implemented through the already-installed PostgreSQL driver.

## Coverage hardening note (not a failed gate)

The coverage run exercised 17,947 statements and missed 4,709, for **73.76% line coverage**. No minimum coverage threshold is configured, so this is not recorded as a regression. Before enforcing a threshold, prioritize low-covered orchestration and integration code such as scheduled tasks, outbox dispatchers, social authentication, external-calendar synchronization, provider-review workflows, and definition/runtime port adapters.

## Checks that passed

- 398/398 PostgreSQL-backed tests on Python 3.12.13 with 73.76% coverage.
- 398/398 PostgreSQL-backed tests inside the production image on Python 3.14.6.
- Python byte-compilation on both Python 3.12 and Python 3.14.
- `pip check` locally and inside the production image.
- Wheel build through the declared Hatchling build backend.
- Docker Compose configuration validation and application-image build.
- Production image runs as non-root `appuser` (UID/GID 1000).
- API smoke checks: `/health`, `/health/ready`, `/docs`, `/redoc`, and `/openapi.json` all returned HTTP 200.
- Checked-in OpenAPI JSON and YAML match the live application: 200 paths and 226 operations, with unique method/path pairs and operation IDs.
- Alembic has a single head; a pristine database upgrades to head, downgrades to base, and re-upgrades to head successfully.
