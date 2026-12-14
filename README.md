# TaqaMind

A modular, provenance-tracked industrial intelligence platform unifying **Machine Learning (ML)**, **Shared Business Analytics (BA)**, **Mathematical Operations Research (OR)**, and **Cross-Engine Integration (CEI)** across **3 industrial sectors** and **8 manufacturing processes**.

## Integrated Bakery workspace

This branch assembles the local Bakery profile on the public database lineage.
The integrated snapshot is `08e86e8553b3d414e7a41021e721310216981543`.
It is a development workspace. It does not provision a production service.

- For the UI use Node 22+ and pnpm. Run `pnpm --dir frontend install --frozen-lockfile`, set `VITE_UPLOAD_PROFILE=bakery_science` before building, then run `pnpm --dir frontend run build`. The shared launcher serves `frontend/dist`.
- Supply the separately licensed or approved web media under `frontend/public/media/videos` **before building**. Check the eight runtime digests in [media provenance](frontend/public/media/videos/MEDIA-PROVENANCE.md).
- Use the project Python environment with `src` on PYTHONPATH. The optional local launcher is tied to a pre-provisioned Windows verification lab with PostgreSQL 17.12 on loopback port 55442, current migrations, per-service configuration, local credentials, private artifact custody and a pinned TLS certificate. A fresh clone does not contain that state. Never use production data or secrets for this profile.
- In that lab run `python session/launch.py scanner` and `python session/launch.py worker` separately. Use `python session/launch.py serve` for the analyst profile or `python session/launch.py owner-serve FactoryOwner` for the explicitly scoped owner lab on port 4198. The owner modes replace the separate owner launcher. Use only the matching pre-provisioned account label and scope file. Owner grants are restricted to the local lab. Provisioning commands create new identities and are not startup commands.
- Local Copilot inference requires the external model and verified native engine files. Set `TQ_LOCAL_PILOT_DIR` to the trusted asset directory if outside the original lab. Run `python session/test_dialogue.py` to check the dialogue rules without model inference.
- For frontend checks run `pnpm --dir frontend run typecheck` and `pnpm --dir frontend run test`. Browser API tests in Vitest use controlled responses. Live PostgreSQL integration tests require a separately configured disposable database. The inherited CI workflow does not automatically qualify this product branch.

---

## 1. Industrial Sectors & Eight Manufacturing Processes

| Sector (`domain`) | Processes (`8 total`) | Primary Analytical & Decision Focus |
| --- | --- | --- |
| **Food & Beverage** (`food_beverage`) | `bakery`, `dairy`, `beverage` | Waste reduction, energy consumption analysis, material/utility cost valuation, FEFO/batch lot allocation (`FB-OR01`), and campaign scheduling (`FB-OR02`) |
| **Iron Manufacturing** (`iron_manufacturing`) | `eaf_meltshop`, `rebar_hot_rolling`, `scrap_yard_reception` | Meltshop/rolling energy & scrap analytics, sulfur/chemical blend & shortage allocation (`OR01.B1`), and heat/furnace scheduling (`OR02.B1`) |
| **Textile** (`textile`) | `weaving`, `knitting` | Yarn/fabric waste analytics, weaving & knitting allocation (`TX-OR-P01`), and sequence-dependent setup scheduling (`TX-OR-P02`) |

---

## 2. System Architecture & Engine Responsibilities

```text
+-------------------------------------------------------------------+
|             Cross-Engine Integration (`taqamind.integration`)     |
|  Planning, waste valuation, decision issuance, measurement gates  |
+-------------------+-----------------------+-----------------------+
                    |                       |
      +-------------v-----------+   +-------v-------------------+
      | Shared Business         |   | Shared Operations         |
      | Analytics               |   | Research (`optimization`) |
      | (`taqamind.analytics`)  |   | 6 OR formulations, HiGHS  |
      | Financial, tariffs, KPIs|   | & CP-SAT solvers, host    |
      | utility alloc, scenario |   | verifiers & R01/R02       |
      | sector extensions       |   | operation attestation     |
      +-------------+-----------+   +-------+-------------------+
                    |                       |
      +-------------v-----------------------v-------------------+
      |   Shared Core (`taqamind.core`) & Domains (`domains`)   |
      |   Contracts, ingestion, lineage, split safety, AutoML,  |
      |   registry lifecycle & local Postgres persistence config |
      +---------------------------------------------------------+
```

- **`taqamind.core`** (`src/taqamind/core/`): Domain-neutral contracts, safe CSV ingestion, header normalization, leakage-safe splitting, dataset/model registries, controlled AutoML, and PostgreSQL configuration/engine contracts.
- **`taqamind.domains`** (`src/taqamind/domains/`): Sector contracts, domain registration, unit/column adapters, and CLI/pipeline bindings for `food_beverage`, `iron_manufacturing`, and `textile`.
- **`taqamind.analytics`** (`src/taqamind/analytics/`): Shared Business Analytics engine handling Decimal financial precision, waste/recovery valuation, energy tariffs, shared utility allocation, scenario comparison, and 8-process applicability gates.
- **`taqamind.optimization`** (`src/taqamind/optimization/`): Single-source Mathematical Optimization core supporting single-objective, lexicographic, epsilon-constraint, and minimax-cost/minimax-regret robust optimization using `SciPy/HiGHS` (`LP`/`MILP`) and `OR-Tools CP-SAT`, guarded by independent feasibility/objective verifiers, `EffectiveSolverPolicyRecord`, and sealed `OptimizationOperationAttestation` (`operation_digest`).
- **`taqamind.integration`** (`src/taqamind/integration/`): CEI workflows enforcing strict cross-factory isolation, approved-price & provenance binding, `require_operation_attestation=True`, and non-execution decision framing (`is_approved_operational_decision` always `False`; human operational approval required).

---

## 3. Scientific Task Eligibility & Qualification Boundaries

- Task modelability and metric eligibility are governed by explicit sector specifications and fail-closed applicability gates ([applicability.py](src/taqamind/analytics/sectors/applicability.py)) rather than unconstrained inference.
- Predicted targets require explicit confirmation/qualification before financial or operational consumption; unconfirmed predictions or incomplete physical measurements (e.g., missing chemical Fe assay, density gate, or fabric specification where required) are withheld rather than silently estimated.
- **Synthetic vs. Industrial Evidence:** Automated regression suites (`tests/`) validate mathematical invariants, leakage controls, accounting rules, and solver attestation on curated synthetic and reference fixtures; **they do not represent full industrial production qualification**, which requires field-calibrated customer data under independent Model Performance Assurance (MPA).

---

## 4. Installation (Python 3.13)

`pyproject.toml` requires **Python `>=3.13,<3.14`**. Choose the isolated virtual environment matching your verification needs:

```powershell
# 1. Create and activate an isolated Python 3.13 virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip

# 2a. Locked reproducible editable install (honors accepted dev + optimization constraints)
python -m pip install --upgrade pip "setuptools>=75"
python -m pip install --no-build-isolation -c requirements-dev.lock -c requirements-optimization.lock -e ".[ml,optimization,persistence,dev]"

# 2b. Standard editable install without constraint files (for unconstrained local testing)
python -m pip install -e ".[ml,optimization,persistence,dev]"

# 3. Verify dependency consistency
python -m pip check
```

Available optional dependency groups in [pyproject.toml](pyproject.toml): `ml`, `optimization`, `persistence`, `research`, `dev`. Exact lock files: [requirements-dev.lock](requirements-dev.lock) and [requirements-optimization.lock](requirements-optimization.lock).

---

## 5. Supported Verification & Execution Commands

### Verified Native Capabilities & CLI Checks
```powershell
# Confirm installed package and native SciPy HiGHS + OR-Tools CP-SAT solver imports
python -c "from taqamind.optimization import is_cpsat_available; import scipy.optimize; print(is_cpsat_available())"

# Sector domain CLI help (supported domain entry points)
python -m taqamind.domains.food_beverage.cli --help
python -m taqamind.domains.iron_manufacturing.cli --help
python -m taqamind.domains.textile.cli --help
```

### Pytest Suites & Accurate Test Accounting
```powershell
# 1. Complete repository test collection (with .[persistence] installed: 2,362 nodes total)
python -m pytest --collect-only -q -p no:cacheprovider tests

# 2. Integrated BA + OR + CEI regression suite (390 distinct nodes)
python -m pytest -ra -q -p no:cacheprovider tests/integration/cross_engine tests/analytics tests/optimization

# 3. Authority-sensitive optimized-Python (-O) check (44 repeat executions)
python -O -m pytest -ra -q -p no:cacheprovider tests/integration/cross_engine/test_cei_wp05_planning.py tests/optimization/test_operation_attestation_r02.py tests/optimization/test_final_assurance_wp08.py

# 4. Persistence configuration unit tests (33 nodes, no live DB required)
python -m pytest -ra -q -p no:cacheprovider tests/core/persistence/test_config.py

# 5. Complete feasible non-live-DB regression suite (2,349 nodes; use short --basetemp on Windows)
python -m pytest -ra -q -p no:cacheprovider --basetemp=C:\t_rcq tests --ignore=tests/core/persistence/test_database.py
```

> [!NOTE]
> **Windows Long-Path Limitation (`test_lc07`):** On Windows, default `%TEMP%` paths reaching `>= 240` characters trigger `_to_long_path()` (`\\?\`) in `src/taqamind/core/registry/_json_store.py`, causing `tests/core/test_wp08_model_lifecycle.py::test_lc07_pending_transition_post_replace_flush_and_subprocess_crash` to mismatch mocked `fsync_directory` parent comparisons. Pass short `--basetemp=C:\t_rcq` when running WP08/WP09 tests on Windows; full long-path verification remains an open maintenance obligation (production registry and test assertions are preserved untouched).

| Test Scope | Verified Result (Python 3.13) | Notes |
| --- | --- | --- |
| Complete `pytest` collection (`tests/`) | **2,362** nodes collected (`0` errors) | Requires `.[ml,optimization,persistence,dev]` |
| Integrated BA + OR + CEI suite | **390** distinct nodes passed | `CEI` (`131`) + `BA` (`156`) + `OR` (`103`) |
| Complete feasible non-live-DB suite | **2,349** distinct nodes passed (`0` failed, `0` skipped) | Uses `--basetemp=C:\t_rcq` on Windows to avoid >=240-char `\\?\` `tmp_path` test-helper mismatch on `test_lc07` |
| Persistence config unit suite (`test_config.py`) | **33** nodes passed (included in `2,349`) | Requires `python-dotenv`, no DB server |
| Authority-sensitive `-O` check | **44** repeat executions passed | Counted separately from distinct nodes |
| Live PostgreSQL integration suite ([test_database.py](tests/core/persistence/test_database.py)) | **13** nodes **DEFERRED** (`not run`) | Explicitly guarded by `TAQAMIND_RUN_DB_TESTS=1` against isolated `taqamind_test` |

---

## 6. Research & EDA Navigation

- Consolidated multi-sector research index: [research/README.md](research/README.md) · machine-readable provenance index (all `307` records): [research/provenance_index.json](research/provenance_index.json)
- Restored publication-eligible scientific CSV registers, feature evidence, catalogs, and collection templates (`90` verified files allowlisted explicitly in `.gitignore`, while raw datasets and `2` contact/outreach CSVs remain excluded under `*.csv`).
- **Food & Beverage (`11` notebooks):** Starter EDA in [notebooks/food_beverage/01_food_beverage_eda.ipynb](notebooks/food_beverage/01_food_beverage_eda.ipynb) + `10` deep EDA notebooks in [research/food_beverage/eda/](research/food_beverage/eda/) + scientific foundation, BA, and OR artifacts under [research/food_beverage/](research/food_beverage/).
- **Iron Manufacturing (`13` notebooks):** Starter EDA in [notebooks/iron_manufacturing/01_iron_dataset_audit_and_eda.ipynb](notebooks/iron_manufacturing/01_iron_dataset_audit_and_eda.ipynb) + `12` deep notebooks (`01`–`12`) in [research/iron_manufacturing/eda/](research/iron_manufacturing/eda/) + research checkpoints, BA, and OR artifacts under [research/iron_manufacturing/](research/iron_manufacturing/).
- **Textile (`0` `.ipynb` notebooks):** Verified scientific foundation, BA, and OR specifications reside under [research/textile/](research/textile/); **no Textile `.ipynb` EDA notebooks exist in accessible repository baselines**.
- **Environment Templates:** [.env.example](.env.example) and [.env.test.example](.env.test.example) provide non-secret configuration templates (`CHANGE_ME` placeholders) for future database setup.

---

## 7. Implementation Status, ADRs & Known Limitations

- **Database Status:** Tracked persistence infrastructure consists of [src/taqamind/core/persistence/](src/taqamind/core/persistence/) (`config.py`, `database.py`, `exceptions.py`), [tests/core/persistence/](tests/core/persistence/) (`33` passing unit tests in `test_config.py` and `13` deferred live PostgreSQL tests in `test_database.py`), and environment templates ([.env.example](.env.example), [.env.test.example](.env.test.example)). `alembic` is declared in the `[persistence]` extra of `pyproject.toml`, **but no `alembic.ini` configuration file or migration scripts/directories exist yet**. Live PostgreSQL 17 runtime execution remains **DEFERRED**.
- **Backend API & Frontend UI Status:** **Not yet implemented.** Only Python domain/engine libraries, orchestration workflows, and domain CLIs currently exist.
- **Architecture Decision Records (Preserved):** [ADR006](docs/architecture/ADR006-record-identity-and-fingerprint-semantics.md), [ADR007](docs/architecture/ADR007-fingerprint-versioning-and-migration-safety.md), [ADR008](docs/architecture/ADR008-prediction-observation-identity-and-provenance.md), and [ADR009](docs/architecture/ADR009-registry-integrity-concurrency-and-transactional-readiness.md). Superseded historical WP/remediation development reports and legacy domain handover drafts were removed from the active tree during `RCQ-WP04` and remain durably recoverable from published commit `61327e3db31c202ff6aea57c65c10e22b3df5a7a` and immutable research commits.
- **Known Limitations:**
  - `SciPy/HiGHS` natively applies `time_limit`, `presolve`, and (for MILP) `mip_rel_gap`; requested threads and seeds are marked unsupported in `EffectiveSolverPolicyRecord` rather than fabricated.
  - Deep Food and Iron `.ipynb` notebooks reference raw third-party datasets excluded from Git redistribution (`research/README.md`).
  - Pre-existing Windows >=240-char `%TEMP%` path handling interaction in `tests/core/test_wp08_model_lifecycle.py::test_lc07_pending_transition_post_replace_flush_and_subprocess_crash` (`_to_long_path()` `\\?\` prefix mismatch during `fsync_directory` mock equality); passes cleanly with `--basetemp=C:\t_rcq`.
