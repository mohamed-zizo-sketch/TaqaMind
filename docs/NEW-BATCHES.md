# Isolated Bakery workspace verification

Frozen tree 37ab0190e859ee8878d8ac561e58011c51c428e1
Matched frozen blobs 799
Isolated tree including test harness 9da882af5c6d938eadbe38e548fb070a12b85e06
Verified patch replay on separate index. No commits.

## Scope

Only the isolated lab at https://127.0.0.1:4198 and its PostgreSQL 17.12 instance on loopback port 55442 were used. The reviewed academic release remains separate. The lab migration 0013_prediction_observations was upgraded, downgraded and upgraded before new observations were published. The downgrade restores NOT NULL, so it cannot be used to discard new observations.

## Browser results

Microsoft Edge headless, existing QA models, synthetic Bakery inputs. Initial session checks before login returned 401. Login succeeded. Before the change the Arabic CSV upload and mapping succeeded but job admission returned 422. The initial mixed run exceeded the test wait and a second run exposed a stale result during refresh. The updated UI waits for the selected prediction. Final runs confirmed the new labels and batch IDs and identical results after reload. Duplicate batches failed at admission with 422. No new model activation was performed.

The latest two database publications, newest first, show (rows, historical links, distinct observations, non-null estimates, sum in kg).

[(4, 0, 4, 4, Decimal('93.327706')), (4, 1, 4, 4, Decimal('93.293136'))]

The worker rechecks Core provenance. A new observation is not a historical record. SQL NULL predictions are never zero. The database trigger compares published identities to the scoped admission. RLS and FORCE RLS were both enabled. Negative access checks include unrelated organization, factory, model, prediction, analyst activation, missing CSRF and expired session.

## Local evidence

See session/before-new.log, session/test-mix.log (stale result), session/mix-final.log, session/pure-final.log, session/duplicate.log, session/guard-new.log and session/platform.log. 11 live routes at 3 sizes had no page overflow. Automated accessibility checks in session/views-final.log cover only the ML panel. TypeScript, ESLint, Vite build and targeted Ruff checks passed. Test data verify execution, not forecast accuracy, performance, deployment or commercial readiness. There was no full retraining or platform-wide functional regression.
