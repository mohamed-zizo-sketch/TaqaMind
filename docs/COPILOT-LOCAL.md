# TaqaMind Copilot — isolated Bakery preview

Open [the local website](https://127.0.0.1:4199/login) with the existing science lab analyst credentials. The ordinary lab stays on port 4198. Both use the **same isolated lab database and existing worker/scanner**. Normal product actions on either port can change that lab. The Copilot endpoint is read-only. Use synthetic test inputs only.

## Try it

1. Start the existing Bakery lab if its PostgreSQL instance is down. With the original installation and trusted certificate in place, double-click `C:\Temp\tq-science-fix\Start-Copilot.cmd` only if 4199 is offline. Keep that window open. On a fresh boot the model may take longer to load. The preview does not install a service.
2. Sign in to Live mode, select the authorized Bakery factory, then open Reports and select a saved forecast. Click **Ask TaqaMind** in the workspace toolbar. Try "Explain this report", "Are these savings realized?" and "Which batch has the highest estimated loss?".
3. In Waste forecast ask "What is MAE?" and compare the model and baseline figures with the evaluation. In Training data ask "Which unit do I choose?". Review actual file units. The assistant cannot approve anything.
4. Enter sends, Shift+Enter inserts a line, Escape closes the drawer. Clear chat discards the in-memory exchanges. A page, forecast, model or factory change starts a new conversation. Sign out after use. No chat transcript is written to the database.
5. To close a manually launched preview press Ctrl+C in its command window. Inference normally unloads three minutes after the last answer. Avoid running the standalone pilot simultaneously on this GPU. To fall back to the previous website use 4198.

## Limits and trust boundary

- The guide and available topics are specific to this Bakery profile. Each request sends the question, up to six topic labels with facets, language and optional ordinal positions, page, locale and selected identifiers to the same-origin API. Only the current question, limited topic context or a page label go into local inference with public guidance. No answer texts or report amounts are sent back for inference. Ask "بالإنجليزي" or "بالعربي" to switch languages. Batch ordinals mean data row order in the selected prediction file. Use "ارجع للموضوع السابق" to return to the previous distinct topic. The assistant can select pairs of checked explanations for follow-ups. It cannot generate arbitrary prose. Do not paste credentials, identifiable customer data or confidential content. Session cookies and CSRF remain browser-managed.
- The API checks login, origin, CSRF and factory capabilities before computation and rechecks before returning evidence. Only the authorized saved projection supplies numerical results. Unsaved changes and older revisions are not merged into the latest report. Report estimates and hypothetical savings are not observed performance. No tool execution, internet search, autonomous approvals, writes or external inference fallback.
- A local model selects a topic with terminology rules. Core explanations are reviewed text. Both modes restrict output to guide sections and scoped facts. No generated guidance may be treated as a control decision. This is a limited preview and may misclassify a question. Only one inference runs at once. Busy requests should be retried later.
- The isolated launcher loads the selected engine from C:\Temp\TaqaMind-LocalPilot. The original standalone demo remains separate. The local mode selector is session/guide.enabled, ASCII 4B or 8B. Use 4B for the faster, smaller classifier. Future commercial inference requires its own privacy, capacity, security and quality review. No Azure or hosted model setup was performed.

## Local checks

From C:\Temp\tq-science-fix in PowerShell, with the original test accounts and trusted certificate in place, the following use synthetic QA data. The browser check signs in and logs out its own sessions. Do not launch a comparison benchmark while inference is resident.

```powershell
$env:PYTHONPATH="$PWD/src"
& ../tq-product-preassembly/venv/Scripts/python.exe session/guide_checks.py
$env:NODE_EXTRA_CA_CERTS='C:/Temp/tq-product-preassembly/private/academic.crt'
& ../tq-product-preassembly/venv/Scripts/python.exe session/cp01-tests.py
node session/cp01-ui.cjs
& "$env:LOCALAPPDATA/Programs/Python/Python313/python.exe" -X utf8 session/copilot_compare.py
& "$env:LOCALAPPDATA/Programs/Python/Python313/python.exe" -X utf8 session/copilot_compare.py --large
```

Keep session/ private. Never transfer this working directory or the lab credential files as deployment artifacts.



