# ManageBills QA review

**Release decision — hold automatic posting to real books.** A supplier invoice posted as a sale, an upload silently lost a bill, and an exact customer question returned a different balance. These failures produced normal-looking results and could survive a debit/credit balance check.

Reviewed revision `016dde8` on 20 December 2026. Application timezone Asia/Kolkata. Python 3.12.16, Django 5.2.20, local MySQL, embedded Chroma, FastAPI and Django under Uvicorn, Chrome via Playwright. Tests used disposable workspaces and synthetic documents. No application code or existing business records were changed.

## Release blockers

### B1 · Supplier invoice posted as a sale

**Live OpenAI and MySQL.** Set the workspace name to Juniper Test Studio. Upload a free-form PDF containing the following text.

```text
Orbit QA Stationery     /     SALES INVOICE     /   ORB-110
Invoice date  01 Apr 2025      Due  30 Apr 2025
Bill to   Juniper Test Studio
Colour printing services     25 x INR 10.00 = INR 250.00
Total payable   INR 250.00
Amount received  INR 50.00 on 02 Apr 2025
Outstanding  INR 200.00
```

The extraction chose receivable and sales, the review returned `complete_and_accurate=True`, the upload indexed successfully and the journal contained the following postings.

| Date | Observed | Expected for the buyer |
| --- | --- | --- |
| 1 Apr | Dr Receivables 250, Cr Sales 250 | Dr the applicable expense or purchase account 250, Cr Payables 250 |
| 2 Apr | Dr Cash 50, Cr Receivables 50 | Dr Payables 50, Cr Cash 50 |

The assistant could find no amount owed to Orbit. The expected remaining payable was ₹200. This single live case establishes the failure mode. Its frequency is unknown. Require the extractor to return issuer and buyer separately. Compare their identities to the workspace before posting. Hold conflicting or ambiguous directions for review. Test the same invoice from each party's perspective. See `ledger/services/imports.py` lines 221–245 and 363–393.

### B2 · Multi-bill files can lose records silently

Combine the sample invoice INV-8801 and another invoice QA-55 into a single two-page PDF in a fresh workspace. Both references were present in extracted text. Upload returned HTTP 200, one bill, zero notes and successful indexing. Only INV-8801 was saved. With an API key configured, the exact template parser also selected only the first invoice. In a separate test combining two built-in forms, the parser correctly rejected the batch.

In local mode a TXT file with two complete labeled records, TEST-555 and TEST-666, also reported success and saved only TEST-666. Repeated field names overwrite one another in the dictionary. Segment the input by bill, track source pages and record counts, or reject the whole file with a clear instruction to split it. See `ledger/services/imports.py` lines 185–205, 248–287 and 327–353.

### B3 · Exact counterparty questions can include other parties

Load two unpaid invoices for Acorn ₹110 and Acorn Retail ₹310. Ask "What is the outstanding amount just for Acorn?" Live planning correctly returned party Acorn. SQL returned ₹420 across both bills. In local mode Acme ₹80 and Acme UK ₹500 each produced ₹580 when asked separately. This occurred within one client. No cross-client disclosure was observed.

Prefer an exact normalized party ID. When only partial names match multiple parties, ask the user to choose. Repeat the tests with similar names in a second client. See `ledger/services/assistant.py` lines 156–162 and 258–259.

## High priority

Bare Python filenames in the tables refer to `ledger/services/`. Other paths are relative to the repository root.

| ID | Reproduction and observed behavior | Required acceptance check | Location |
| --- | --- | --- | --- |
| H1 | Live scan QA-102 with issue time 11:23:00 failed on two uploads. A traced run rejected both extraction attempts because the returned time had a timezone. Removing only the time allowed the ₹1,250 scan to import, index and answer correctly. | Accept a stated local time, normalize or clearly reject offsets, and keep missing times null. | `imports.py:54–79,363–389` |
| H2 | In local mode an unknown customer, Missing Industries, produced the entire ₹890 balance. In a separate demo an unknown invoice 123456 and an existing identifier abc both returned ₹173,160 for 25 bills. The abc bill was ₹10. | Preserve unknown filters and supported number formats. A failed match must never broaden a specific question to the workspace. | `assistant.py:60–89,156–168` |
| H3 | In local mode “What was paid on 2025-04-10?” returned ₹280 cumulative payments. Only ₹20 was paid that day. “Due next month” returned ₹890 of existing due bills. FY 2025-26 produced an invalid-date error. | Distinguish a date range from a snapshot, honor the workspace fiscal month and reject unsupported phrases explicitly. | `assistant.py:106–127,284–299` |
| H4 | An invoice with payments ₹20 and ₹35 returned both a maximum and an average of ₹55. Grouping by month gave the correct ₹35 and ₹27.50. A separate “paid in full” query counted four bills, of which two were partially paid. | Calculate payment statistics over settlement rows. Count fully paid bills only when the remaining balance is zero. | `assistant.py:284–316,338–369` |
| H5 | An April invoice with a ₹30 dispute opened on 28 May appeared in the 30 May snapshot but disappeared from “Disputes in May 2025.” | Support dispute opening and resolution dates, and distinguish new disputes from open balances as of a date. | `assistant.py:43,286–299`, `books.py:31–44` |
| H6 | A local CSV with valid mandatory headers, `payment=80` and a valid `paid_on` posted a ₹100 invoice with ₹0 paid. The documented field is `paid`. The import showed no warning. | Flag unknown financial columns and unmatched payment dates before committing. Preview the mapped fields. | `imports.py:35–95,327–353` |
| H7 | Create an INR workspace with no documents, post a ₹5,500 journal, then change currency to USD through admin. The edit succeeds. The stored amount is still 5,500 and now reports in USD. | Lock currency as soon as a monetary posting exists or require an audited conversion. | `ledger/admin.py:18–19` |
| H8 | Two identical ₹4.12 payment submissions both succeeded, raising the paid amount from ₹30 to ₹38.24. Two concurrent ₹60 payments on a ₹100 bill correctly produced one success and one rejection. | Preserve row locking and add a unique operation ID for retries. Two intentional payments must remain possible with distinct IDs. | `ledger/views.py:165–201`, `static/app.js:379–393` |
| H9 | In Stripe fixtures a newer Pilot purchase succeeded. An older pending Starter checkout succeeded asynchronously afterward and replaced Pilot. Repeated event IDs on the same purchase were handled correctly. | Specify whether order or settlement time controls entitlement. Enforce the rule across purchases, including delayed events. | `ledger/payments.py:67–98` |
| H10 | Receivables showed ₹830 across three open invoices. Its Open drill-down included an unissued ₹900 bill, displaying four rows worth ₹1,730. A bill dated April 2025 also downloaded as ₹100 unpaid as of January 2024. | Apply the same issue-date cutoff to cards, filtered views, evidence and historical PDFs. Put future documents in a labeled view. | `books.py:31–47,124–149`, `ledger/views.py:134–146` |

## Medium priority

| ID | Observation | Recommended change |
| --- | --- | --- |
| M1 | In local mode a dispatch-code question returned ORANGE, the deposit code from another document, instead of MINT-541. A question about a nonexistent moon code returned the same unrelated text. | Require more than a shared generic word. Use relevance thresholds and abstain if the passage does not answer the question. See `assistant.py:204–243`. |
| M2 | A fully settled bill OLD-101 produced “couldn’t find supporting records” when asked for its balance. Empty payment periods produce the same wording. | Distinguish zero, unknown identifier and failed retrieval. Show the matched paid bill as evidence. |
| M3 | The Recurring screen had two payable schedules worth ₹230 at face value. Local “Upcoming recurring payments” also included a ₹250 receivable and reported ₹480. It quoted ₹110 for a partly settled installment with ₹60 open. | Separate expected collections, scheduled face amounts and unpaid installments. Support date ranges with multiple occurrences. |
| M4 | A same-day 06:00 payment was accepted for a 17:00 issue. An ISO timestamp with an offset had its offset stripped, while an offset in a dedicated time field was rejected. | Define one time policy. Reject or separately classify prepayments, and validate conflicting timestamp fields. |
| M5 | The API returned 100000000000559.98 for a valid large test balance whose exact row sum was 100000000000559.99. | Keep financial amounts as exact decimals or integer minor units across the API, browser and charts. |
| M6 | A PDF rendered “München 株式会社 東京” as “München”. Both the stored row and browser retained the full party name. | Add font coverage and shaping for supported scripts. Verify rendered glyphs and extracted text for every document type. |
| M7 | A dispute reason was stored but absent from the bill dialog. Save defaulted to Resolve all disputes. No individual case selection was offered. | Show reason, date and remaining amount per dispute. Require an explicit choice before resolving all. |
| M8 | Uploading a 2014 bill from Reports left 2014 absent from the year selector until a full page refresh. | Refresh available fiscal years after a successful import. |
| M9 | The Disputes chart summed ₹50,860 of original invoice values when the disputed amount was ₹10,035. Searching and filtering affected rows while leaving the chart unchanged. | Label the chart measure, basis and filter scope. Prefer disputed amounts and scheduled due dates in their respective views. |
| M10 | In fixture tests a failed intent later became expired when the checkout expired. The event history retained the failure. Success-return and cancellation URLs displayed identical billing content in Chrome. | Preserve attempt outcomes separately from session status. Show pending, cancelled and confirmed states with reconciliation after a webhook. |
| M11 | Starting a demo and then signing in through the login page retained the previous demo ID and the demo's remaining 30-minute session expiry. The authenticated workspace was correct. | Clear demo-specific session state and restore the normal signed-in expiry on login. |
| M12 | Demo clients were hidden from the admin Client list but selectable on the journal creation form. A journal can therefore be assigned to a temporary workspace. | Keep temporary clients out of permanent accounting forms and clearly mark any permitted demo views. |
| M13 | Live chat classified an April gross-profit question as unknown. Local follow-ups such as “And last month?” ignored the prior question. Leaving Chat and returning removed the thread. | Connect financial statement queries to the same audited calculations as Reports. Make unsupported requests explicit and retain context within the session. |
| M14 | Re-exporting INV-8801 collapsed three item rows into one amount. A paid payment voucher exported as a purchase bill. These are current ledger limitations. | Preserve original document type, item quantities, unit prices and settlement references if faithful reconstruction is required. Label reconstructed copies. |

## Lower priority and unusual behavior

| ID | Observation | Recommendation |
| --- | --- | --- |
| L1 | USD 1,234,567.50 displayed as $12,34,567.5 in the table and USD 1,234,567.50 in the dialog. | Share the currency formatter across screens and exports. |
| L2 | References AC/100 and AC100 both map to ac100. AC-100 and AC 100 both map to ac-100. | Include a stable identifier in download filenames. |
| L3 | GET /upload/ with no content length returned 413, while other write-only routes returned 405. Unknown sort and status values silently fell back to defaults. | Validate method first. Return a useful parameter error for unsupported options. |
| L4 | The no-results message was partly outside the visible mobile table at 390 px. After responsive layout settled, none of the nine screens overflowed the document at the five tested widths. | Render empty states outside the horizontally scrollable table. |
| L5 | A workbook whose amount formula had no cached result was rejected with a general bill-fields message. | Identify the affected sheet, row and cell and ask for saved values or a recalculated workbook. |
| L6 | Reindexing a nonexistent client returned “Indexing complete.” | Report zero matches and use a distinct exit status for an explicit unknown client. |
| L7 | Amounts in words were unavailable for AED, JPY and CHF in helper tests, and for a maximum-sized INR amount. The numeric amount still printed. | Document supported currencies and ranges or add appropriate fallbacks. |

## Route and output test matrix

All 14 top-level Django URL patterns and the FastAPI ledger endpoint were exercised, along with static assets. The isolated ASGI access log recorded 650 HTTP requests including assets and redirects. This count includes repeat requests. The existing suite passed 51 tests with 88% combined statement and branch coverage of application code, excluding tests and migrations. Exploratory checks were additional to this measurement.

| Area | Exercised | Result |
| --- | --- | --- |
| `/`, `/login/`, `/logout/` | Anonymous redirect, invalid credentials, password toggle, owners, staff, deactivated owner, no workspace, logout | Correct workspace and access results. See M11. |
| `/demo/` | Two isolated guests, repeat entry, guest checkout, forced expiry, background cleanup, manual purge | Started at 1,800 seconds. Access stopped immediately after advancing expiry. MySQL records were gone at the 12-second check. Real Chroma removal also covered by the suite. |
| `/admin/` | Login, logout, index, app indexes, password form, search, list/add/detail/history/delete page access for all seven ledger models and Django users/groups | Created and edited a plan, created a client and journal, deactivated/reactivated a client and checked payment history. Read-only models refused add/delete. See H7 and M12. |
| `/api/ledger/` | Overview, receivables, payables, due, disputes, recurring, 58 section/sort/direction combinations, 24 section/status combinations, search, invalid pages, limits and session checks | No sort-order or page duplication failure on the fixture. See H10, M5, M9 and L3. |
| `/samples/<kind>/` | Invoice PDF, voucher PDF, TXT, CSV, XLSX, invalid kind and existing sample ZIP | Each set imported ten bills. Re-upload of identical files rejected. XLSX filter, headers, range and frozen panes checked. |
| `/upload/` | Empty, duplicate, broken, encrypted, unsupported, wrong currency, invalid date, zero-byte, multiple files, exact limit, over limit, multi-sheet Excel, plain text, DOCX, PDF, images and batches | 5,242,880 bytes accepted in demo and signed-in mode. Larger files rejected. 60 rows ran sequentially and 61 hierarchically. One bad row in a 61-row file left zero bills. See B1, B2, H1, H6, M4 and L5. |
| `/chat/` | Local and live plans, snapshots, grouping, multiple settlements, unrelated questions, support links, text quotations, missing data, empty input and 601-character prompts | 121 bills worth ₹12,100 returned the full total and five evidence links. Real embeddings, text retrieval and a verbatim quote succeeded. See B3, H2–H5, M1–M3 and M13. |
| `/bills/<pk>/pdf/` | All ten sample bills, payable and receivable, paid, disputed, historical, foreign owner, malformed dates, long descriptions, large values and international names | All ten sample references, parties and balances matched their ledger rows. See H10, M6, M14, L2 and L7. |
| `/bills/<pk>/update/` | Partial/full payment, overpayment, disputed balance, resolution, duplicate and concurrent requests, future bill and other owner | Invalid and cross-owner writes rejected. See H8 and M7. |
| `/reports/<year>/<kind>/` and `/reports/<year>/<kind>/csv/` | Trading, P&L, balance sheet and journal, filled and empty years, different start months, opening stock, losses, overdrafts, prior-period settlements, pagination and invalid kinds | PDF and CSV detail totals matched. All 12 fiscal start months balanced. Large test produced 13–14 pages per report with 125–128 rows and no missing references. |
| `/checkout/<plan_id>/`, `/stripe/webhook/` | No configuration, demo, simulated success/failure, signed events, invalid signature, mismatched session, amount/currency, replays, delayed and out-of-order events | Unconfigured endpoints returned 503. No live charge. See H9 and M10. |
| Frontend and maintenance | Chrome at 320, 390, 768, 1024 and 1370 px across nine screens, navigation, selection, downloads, Chroma recovery, reindex and purge commands | Browser regression passed. No uncaught application JavaScript errors observed. See M8, L1, L4 and L6. |

### Reconciliation of the five sample documents

All figures below are INR. The debit and credit detail columns sum the journal postings included in each report. The handwritten summary is a separate financial calculation.

| Report for April 2026 through March 2027 | Entries | Debit total | Credit total | Summary |
| --- | ---: | ---: | ---: | --- |
| Trading account | 5 | 75,090.00 | 75,090.00 | Gross profit 28,570.00 |
| Profit and loss | 9 | 93,750.00 | 93,750.00 | Net profit 9,910.00 |
| Balance sheet | 15 | 133,800.00 | 133,800.00 | Assets and liabilities plus equity each 44,880.00 |
| Debit and credit register | 15 | 133,800.00 | 133,800.00 | Ten bills and five settlements |

The separate 60-bill demo produced 106 register rows and ₹7,00,110 on each side. The checked-in seven-page statement packet, two-page register, individual invoice and 15-row CSV were readable. The local Django check, migration consistency, Ruff, JavaScript syntax and dependency checks passed. Django's deployment check emitted four warnings for local HTTP settings covering HTTPS redirects, HSTS, session cookies and CSRF cookies.

### Test boundaries and release recommendation

- Only synthetic documents and questions were used for live OpenAI calls with the configured chat and embedding models. Live results can vary across calls. A successful review response by itself does not establish posting accuracy.
- Stripe credentials were unavailable. Real checkout, bank settlement, webhook delivery and refunds remain unverified. The signed fixture tests used Django's test client and the event-ordering cases used simulated events.
- Browser testing used Chrome at desktop and mobile viewport sizes. Physical devices, Safari, Firefox, full-scale production load, every provider response and every possible document variation remain untested. No production deployment or destructive testing on existing data was performed.
- The reported coverage is for the existing automated suite. The exploratory findings should become repeatable regression tests, starting with B1–B3. Add source-to-ledger review, an auditable correction or reversal workflow, and explicit warnings for partial extraction. Reconcile imported source counts, direction, currency, issue dates and settlement amounts before releasing automatic posting.
