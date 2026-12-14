# Isolated Bakery decision support

Frozen tree 37ab0190e859ee8878d8ac561e58011c51c428e1
Matched frozen blobs 799
Isolated tree including test harness 9aaa3a6682ed7a42f0f11515d955e6774f4d13a5
Verified patch replay on separate index. No commits.

## What runs

The only live target is https://127.0.0.1:4198/workspace/ml. PostgreSQL stays on the loopback lab. No frozen source, engine, database schema or deployment package edits were required for this change. A one-time authorized lab data operation used the migration identity and identity broker under the organization authorization epoch lock, after matching each logged-in analyst to a single custom-role membership and a single active factory grant. Only LOGIN and QA6 science_analyst received analytics:create, optimization:execute and integration:execute. The reviewer and QA5 were negative controls. The permissions remain in the isolated database and do not travel in the source patch. Do not grant this custom role to additional users. Use the tenant administrator's role-management procedure to remove these three permissions when retiring the trial.

Use the active model and a saved, complete prediction. The scoped POST comparison reads database predictions and authorized artifact data, checks scope before and after computation, and runs an isolated bounded process outside transactions. The request supplies assumptions only. The normal prediction worker and canonical publication process are unchanged. A comparison has no database write, financial posting, durable CEI publication, approval or equipment action. Editing assumptions clears results. Reloading requires recalculation.

## Interpretation

The default inspection prioritizes predicted waste divided by planned output. Peer medians use at least five historic same-line and same-product training records. They do not establish causal attribution or model feature importance. The review choices are diagnostic prompts. No intervention effectiveness is inferred.

The baseline is predicted kg times lost material plus current handling per kg. The analyst supplies an independent hypothetical remaining quantity for the same output. Only this hypothetical quantity enters CEI OptimizationPlanningWorkflow and native HiGHS FB-OR01. Both compatible paths have linear costs, with capacity limiting the alternative. The exact verifier requires integral objectives. The application represents CUR in explicit subdivisions of EGP and checks the inverse scaling, conservation and allocation against the attested candidate. Economics uses BA evaluate_counterfactual_scenario with material loss, handling and one-time incremental cost only. No actual tariff, energy savings, recovery credits, taxes or industrial qualification are inferred. Excessively precise or infeasible combinations can be withheld. No synthetic price authority is opened.

## Evidence

Run from C:/Temp/tq-science-fix with the existing lab session and venv. Test accounts and private configuration stay local.

- node session/plan.cjs QA6 runs a new synthetic Arabic CSV through mapping, prediction worker, reload and comparison in Edge. It creates new QA records. For comparison only use node session/plan.cjs QA6 saved.
- node session/plan.cjs LOGIN saved tested the saved PLAN-202612 series with hypothetical assumptions, without uploading to the owner's account.
- python session/decision_checks.py covers access, negative and invalid inputs, adverse economics, fractional quantities, reviewer separation and logout.
- python -m pytest -q session/test_bakery_plan.py ran 15 cases successfully. Vite, tsc --noEmit, ESLint src and targeted Ruff on the scenario and workspace modules passed.
- 1440 dark, 768 light and 390 Arabic RTL checks passed with zero page overflow and no automated axe violations within the comparison panel. These are focused checks. The Windows server logged socket reset warnings during automated navigation. No final workflow assertion failed. The initial workspace schema failure, stale type import lint and fractional objective rejection were corrected before final runs.

Test values in EGP were 5 material, 10 current handling, 6 alternative per kg, 40 kg capacity, 80 kg residual and 20 trial cost. For 93.327706 kg predicted the indicative cost changes from 1399.92 to 1060.00. The 339.92 difference is conditional. At unchanged mass only the routing benefit less the trial expense remains, 140.00.

## Local evidence SHA-256

c549447955ece6d15fe3d72dd2447efe47c31ff1558753d58b949d27d89e9625  session/plan-release.log

b0c372f8a1b6a845a7ab4c1c5cfd3cb0fb476b7185a129c24df9c6034cab5d4f  session/plan-customer.log

e354fab4c932d1cf875ff5eb6e661c7597bdd6960d71d05e4cddf5a326bd4ec5  session/check035254.log

43bc36fc25e5aa288af09ef299d33c33c873808513792af9da7473c95d0e6ca2  session/scenario-unit.log

1974000478485778d72a98c49ae26f4a6658e3d417f3a4e497dc92c71edddd23  session/LOGIN-result1440.png

f952c7a14a58083649c06af43b9c6f40235183a2200bb85f140ccadff91371a9  session/LOGIN-form1440.png

8a7b43effb35e2573d433484d43fac3f0871d904667817b58830bd7c5f738a35  session/QA6-result390.png

7b1d1d28832c065234b1ee13a6a990fdad45db3fe268192143c62e3e0bdb4df3  session/QA6-result768.png

