# WP10-C4 Energy V2 integration

The three sector domains register eight accepted Energy V2 tasks alongside their eight existing Waste tasks. The task identity is the domain, process and task ID. Model, dataset, record lineage, training reuse and evaluation authorities retain their existing Core scope. The same factory may have separate active Waste and Energy models.

## Supported operations

- `IronEnergyPipelineService`, `FoodBeverageEnergyPipelineService` and `TextileEnergyPipelineService` delegate to the same `EnergyPipelineService`.
- `prepare_collection` creates an evidence-bound research artifact with trusted mapping, semantic validation, cleaning and declarative feature engineering. It creates neither training membership nor protected evaluation activity.
- Iron and Food can opt in to `synthetic_verification=True` for explicit controlled fixtures. Use `prepare_synthetic_training`, `train_synthetic`, `evaluate_synthetic`, `transition_synthetic` and `predict_synthetic` with exact factory and task identities. Core governs their split, development training, reusable result, protected evaluation, activation and artifact integrity.
- Synthetic verification runs execute inside an isolated, ephemeral per-instance workspace (`synthetic_workspace`) tracked with caller-declared fixture provenance (`fixture_provenance`). Synthetic workspaces are explicitly non-restart-recoverable, reject cross-workspace fixture handoffs, bind input byte SHA-256 hashes without claiming cryptographic or independent proof of synthetic origin, close synthetic execution access prior to directory removal while allowing safe cleanup retry on transient filesystem failure, and can be safely disposed with `close_synthetic_workspace()` or a context manager without mutating ordinary collection stores. Production application handlers must never expose the research-only `synthetic_verification=True` toggle or accept `fixture_origin` declarations as an industrial training authorization mechanism.
- Textile has no synthetic operational toggle on its sector facade. Its two Energy tasks remain collection-only with empirical modeling deferred. Its four industrial ML tasks remain unqualified.
- Synthetic operation requires an explicit available utilization field. The existing Core leakage authority also needs representable predictor content across all partitions. Supply nullable fields with their known values or an explicit missing cell where the contract permits.
- CSV headers bound to canonical physical measurements use their declared contract units. A physical alias requires explicit source-unit approval. Differences in dimensions fail mapping. Header and approval normalization use the same whitespace rules.

## Physical meaning

The prospective nameplate formula uses rated active kW, planned hours and the supplied percentage divided by 100. The result is theoretical kWh. Missing or absent utilization leaves that result unavailable. Zero utilization remains distinct and is subject to the task's accepted bounds. The measured target remains an independently observed event-level quantity. A genuine measured zero is retained as zero. A missing target remains unavailable. Apparent kVA, peak or demand kW, thermal energy and allocation of shared electrical utilities have their own measurement boundaries.

Accepting a correct software fixture does not qualify a factory. The scientific owner decisions and missing operating inputs remain in the C4 evidence. No universal utilization fallback or new expression language was introduced. Cases involving historical sector-local service APIs, CLI workflows and industrial Energy readiness retain their explicit checkpoint dispositions.
