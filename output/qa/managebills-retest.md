# ManageBills remediation and retest

20 December 2026 • Local MySQL, embedded Chroma, Django, FastAPI and Chrome on macOS

All 34 findings in the [original review](managebills-qa.md) have corresponding changes. The 76-test Django suite passed, including 25 added regression tests. The three original release blockers passed their targeted reproductions. Keep human review enabled for real documents.

## Release blockers

| Finding | Change and verification |
| --- | --- |
| B1 • Direction | The reader separates issuer and buyer and checks workspace identity. The synthetic Orbit invoice was read through live OpenAI as a payable of INR 250. A payment of INR 50 left INR 200, confirmed via chat. The tests reverse the workspace perspective and require a review for conflicting roles. |
| B2 • Missing bills | The entire mixed sample PDF or repeated labeled text input is rejected. A 61-row CSV posted and indexed all 61 bills. A bad final row posted zero. |
| B3 • Customer matching | Normalized names prefer an exact match. Ambiguous partial names require clarification. Live questions returned INR 110 for Acorn and INR 310 for Acorn Retail. |

## High priority

| Finding | Verification |
| --- | --- |
| H1 • Times | A live scan retained 11:23:00. Tests cover missing clocks, separate offsets, rollover to the next local day and timestamp conflicts. |
| H2 • Unknown filters | Missing Industries yielded no match. Invoice abc returned only its own INR 110 balance. Numeric and unknown identifiers do not expand to the whole ledger. |
| H3 • Periods | The live single-day query returned INR 20. Tests cover as-of balances, next month and a July fiscal start. |
| H4 • Statistics | Settlements of 20 and 35 produced a maximum of 35 and an average of 27.50. Only zero-balance bills qualified as paid in full. |
| H5 • Disputes | Tests distinguish cases opened in May, resolved in June and open as of a specific date. |
| H6 • Columns | Payment aliases map to the paid amount. Unknown standard-register columns and unmatched payment dates fail before posting. |
| H7 • Currency | A journal alone locks currency. A workspace with only an empty document can still change it. |
| H8 • Duplicate actions | Concurrent retries with the same operation ID applied once. Distinct IDs permit equal payments. Concurrent overpayments and duplicate import confirmation were rejected. |
| H9 • Plans | A late paid Starter event left the newer Pilot entitlement intact. Signed fixture replay, session, amount and currency checks passed. |
| H10 • Issue cutoff | Current rows exclude future records. The Future bills panel lists them separately, and a pre-issue bill PDF returns 404. |

## Medium priority

| Finding | Verification |
| --- | --- |
| M1 • Notes | Local lookup returned the dispatch code MINT-541 and declined the unrelated moon code. Live retrieval quoted the correct source. |
| M2 • Zero balances | A settled bill retained its evidence link and returned zero. Empty payment periods returned zero, distinct from an unknown reference. |
| M3 • Forecasts | A partially settled payable with 60 remaining and two later installments of 110 projected 280. A recurring receivable was excluded. |
| M4 • Chronology | Same-day payments before issue and conflicting explicit clocks were rejected. |
| M5 • Precision | A large card total was preserved as 100000000000559.99. API totals and chart data use decimal strings. |
| M6 • Fonts | Extracted text included 株式会社 in the bill and all four report PDFs. Rendered invoice, voucher, P/L and register pages showed München 株式会社 東京. |
| M7 • Cases | Chrome opened two disputes, selected one for resolution and immediately reopened the bill. The remaining USD 15 was correct after fixing a stale preview. Resolving all requires confirmation. |
| M8 • Report years | Importing a 2014 bill from Reports made 2014 selectable without reloading. |
| M9 • Charts | A filtered disputed amount of 50 was plotted for a bill worth 560. Recurring charts use scheduled due dates. Headings identify the measure. |
| M10 • Billing | Chrome distinguished pending, cancelled, failed and confirmed returns. A failed attempt remained visible after expiry. Reconciliation was tested with a simulated provider response. |
| M11 • Session | Signing in cleared the previous demo ID and restored normal login expiry. |
| M12 • Admin | Chrome opened the accounting admin lists and journal form. The demo client was absent from permanent client choices. |
| M13 • Statements | April gross profit was calculated from ledger entries. Chrome restored the thread on reload and answered the follow-up about last month. |
| M14 • Reconstruction | New sample imports retained three invoice lines and two payment voucher lines, unit prices, source type and references. Line, tax and discount reconciliation is tested. |

## Lower priority

| Finding | Verification |
| --- | --- |
| L1 • Currency formatting | Chrome displayed USD 1,234,567.50 with Western grouping and two decimal places. |
| L2 • Filenames | AC/100 and AC100 produced different download filenames. |
| L3 • Methods and parameters | GET on upload returned 405. Unknown sort and status returned 422. Unknown sections returned 404. |
| L4 • Mobile | All 11 workspace panels fit a 390 px viewport. The empty message was fully visible. |
| L5 • Excel | The formula error identified the sheet, row and A2 cell, with instructions to recalculate. |
| L6 • Reindex | An unknown client produced a command error. |
| L7 • Words | AED, CHF, JPY and maximum-sized INR values had an English amount fallback. |

## Operations and boundaries

- The demo Chrome test covered all five downloads, review and confirmation, payments, disputes, chat evidence, isolation, navigation and all eight PDF/CSV options across two years. Signed-in browser checks also covered corrections and import error downloads.
- Exactly 5,242,880 bytes were accepted. One additional byte was rejected. The backup command and the daily scheduler produced private dumps in a test directory. The command restored the sanitized output into a separate schema and compared all table counts. Real scheduled backups remain opt-in.
- Django checks, migration consistency, dependency checks, Ruff, JavaScript syntax and Git whitespace checks passed. Local HTTP retains four deployment warnings. A simulated HTTPS configuration with explicit HSTS options passed the deployment check. No public site was deployed.
- The local managebills database received additive migrations 0006 and 0007. Bill, settlement, dispute, document and journal row counts were unchanged. The restarted service answered on 127.0.0.1:8000.
- Live AI calls used synthetic inputs only. Results may vary. The original files are not retained, so historical item details cannot be backfilled automatically. A matching template can still post immediately via the legacy API. Browser imports require approval.
- Stripe was tested with signed fixtures and simulated reconciliation only. Real checkout, delivery and funds transfer remain unverified until credentials are available. Plan purchases remain one-time. The tests did not cover every script, physical device, browser, production traffic level or arbitrary document layout.
