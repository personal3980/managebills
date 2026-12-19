# ManageBills

ManageBills turns invoices, vouchers and spreadsheets into a client-specific MySQL ledger. It includes a Django administration site, a FastAPI dashboard endpoint, PDF exports, Stripe Checkout and an assistant that can query the current workspace.

## Try it locally

On a configured checkout, run the following from the project root.

```sh
source .venv/bin/activate
python -m uvicorn config.asgi:app --host 127.0.0.1 --port 8000
```

Open [ManageBills](http://127.0.0.1:8000/). Select **Explore live demo** for an isolated 30-minute workspace with 60 sample bills. No account is required. Use two independent browser profiles to try separate demos. Tabs in one profile share a session.

1. Open **Upload bills**. Use **Select** to load a sample directly or click its name to download it. Choose **Import file** to post one document at a time.
2. Search for **Bright Works** after importing the PDF. Open its row to download a bill, record a partial payment or open a dispute.
3. Ask **What is pending for Bright Works?** Then try **How much is overdue?**, **Show disputed amounts by party**, **What was outstanding as of 2025-03-31?** or **Show payments by month** using dates in your data.
4. Open **Reports**, select a financial year and choose **PDF** or **CSV** for a statement or the debit and credit register.

The five samples cover ten distinct bills. The PDF sales invoice creates an open receivable. The PDF payment voucher posts an expense and its settlement. The text voucher creates an unpaid expense. The CSV and Excel registers include partial payments, open disputes, recurring bills and an asset purchase. Sample amounts use the workspace currency. Each sample uses fixed bill references to prevent duplicate posting.

**Importing samples in a signed-in account changes its books.** Downloads and selection alone do not post anything. Use the demo for practice.

The demo cannot make purchases or sign in to admin. Use fictional documents. Access closes at the original deadline even if the visitor keeps using the site. The server checks every 10 seconds for expired clients, sessions, related MySQL records and Chroma collections. A disconnected server performs cleanup on its next startup. Physical deletion can lag during outages. Failed Chroma deletions retain only a random namespace in the retry table. Local cleanup does not control retention at third-party processors or in backups.

## Install on another machine

Use Python 3.12, MySQL with UTF-8 support, and the native MySQL client development headers. The project was tested on macOS with Homebrew MySQL. On Debian or Ubuntu install the equivalent of `python3-dev`, `default-libmysqlclient-dev`, `build-essential` and `pkg-config`.

For Homebrew, start MySQL if it is not already running. If the mysqlclient build cannot locate zstd or OpenSSL, set these variables in the installing shell.

```sh
export MYSQLCLIENT_CFLAGS="$(mysql_config --cflags)"
export MYSQLCLIENT_LDFLAGS="-L$(brew --prefix zstd)/lib -L$(brew --prefix openssl)/lib $(mysql_config --libs)"
```

Create an environment and a private configuration. The following commands preserve any existing `.env`.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python - <<'PY'
import os, secrets
from pathlib import Path
if not Path(".env").exists():
    template = Path("example.env").read_text()
    with os.fdopen(os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as dest:
        dest.write(template.replace("DJANGO_SECRET_KEY=", "DJANGO_SECRET_KEY="+secrets.token_urlsafe(60)))
PY
```

Review [example.env](example.env). The defaults assume a local MySQL user `root` with password `root`, port 3306 and database `managebills`. These are local development values. Set a separate least-privilege account for deployment. Enter the MySQL password at the prompt.

```sh
mysql -h 127.0.0.1 -u root -p -e 'CREATE DATABASE IF NOT EXISTS managebills CHARACTER SET utf8mb4'
python manage.py migrate
python manage.py createsuperuser
python -m uvicorn config.asgi:app --host 127.0.0.1 --port 8000
```

Use the ASGI command above. It runs FastAPI, Django, static files and the maintenance loops on one origin. Django's standalone development server omits the dashboard API and scheduled cleanup. Run a single ASGI worker with this embedded Chroma configuration. Stop and restart the server after editing `.env`.

## Manage clients

Go to [Django admin](http://127.0.0.1:8000/admin/) with the superuser account.

1. Add a user without staff or superuser permissions.
2. Add a **Client**. Choose that user as owner, set a business name, currency and fiscal start month. One owner maps to one client workspace. The default is INR with an April start and Asia/Kolkata time.
3. Create plans as needed. Assign a plan manually or let a client buy it through Checkout.
4. Use **Activate clients** or **Deactivate clients** on the Clients page. Workspace access is checked on every request, including the FastAPI read endpoint.
5. Inspect documents, bills, purchases and webhook events in admin. Add balanced journal entries for financial statement adjustments. Bill settlements are separate from plan purchases.

Each bill belongs to one counterparty and source document. Both relationships must match the session's client. URL parameters never select a workspace. Money is stored as decimal values. Each workspace uses one currency with two decimal places. The app rejects mixed currencies and performs no conversions.

## Import rules

The server accepts **one non-empty file of at most 5 MiB (5,242,880 bytes)** per request for every user. CSV is UTF-8. Excel supports XLSX with a header row on each populated worksheet. DOCX reads paragraph text. PDF supports unlocked files. Scans can use PNG, JPEG or WebP. Expanded Office archives are limited to 40 MiB and images to 30 megapixels.

The importer reads the visible fields of the sample documents directly, even with OpenAI enabled. For the invoice and payment voucher it checks each quantity times its rate, the subtotal and the final amount. The CSV and Excel samples use readable column headings mapped to the fields below. This compact upload format also works without an API key.

```csv
number,party,kind,issued,due,total,currency,category,paid,paid_on,disputed,disputed_on,reason,recurring,description
INV-001,Oak Studio,receivable,2025-04-01,2025-04-30,1250.00,INR,sales,200.00,2025-04-15,50.00,2025-04-18,Quantity mismatch,none,Design services
```

| Field | Rule |
| --- | --- |
| number, party | Required. A number must be unique per party and direction. |
| kind | `receivable` or `payable` from the owner's perspective. |
| issued, due | ISO calendar dates. Due must be on or after issue. |
| issued_time, paid_time | Optional local times in `HH:MM:SS` format. The CSV sample uses the equivalent headers **Issue time** and **Payment time**. |
| total, currency | Positive amount with up to two decimal places and the workspace's currency code. |
| category | Receivables use `sales` or `income`. Payables use `purchases`, `expense` or `asset`. Defaults are sales and expense. |
| paid, paid_on | Optional initial payment and its date. Additional payments can be recorded in the UI. |
| disputed, disputed_on, reason | Optional initial open dispute, date and reason. Paid plus disputed cannot exceed the total. |
| recurring | `none`, `weekly`, `monthly`, `quarterly` or `yearly`. Mark one bill per ongoing schedule. |
| description | Optional text. |

A duplicate document or conflicting bill rolls back the entire batch. The original upload is processed in memory. MySQL stores document metadata, normalized bills, payments, disputes and text passages for supporting notes. A text voucher can contain one labeled field per line. Review the imported values against the originals you keep.

The importer reads spreadsheets in batches of 30 rows, PDFs in up to six-page sections and long text in sections of 16,000 characters. One or two sections run sequentially. For larger jobs a supervisor assigns independent sections to up to four workers, preserves their order, validates all sections and commits once. Work is synchronous. Split files at invoice boundaries when a single invoice could span sections. The spreadsheet path expects one bill per row.

## OpenAI and retrieval

Put a fresh project key in `OPENAI_CHAT_API_KEY` in the private `.env`. Use a model that supports image and PDF inputs and structured outputs. Default models are `gpt-6-luna` and `text-embedding-3-small`. See the [file input guide](https://developers.openai.com/api/docs/guides/file-inputs) and [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs).

When configured, uploaded content, bill descriptions, notes and questions may be sent to OpenAI, including in the demo. Responses requests set `store=False`. Configure appropriate data controls and spending limits before enabling public access. Never commit keys or put them in client-side JavaScript.

- The extraction agent produces a typed candidate. The app checks monetary values, dates and currency. Known spreadsheet templates are reconciled against the original rows. A separate model call checks other candidates against their sources. Failed checks trigger one new extraction. Unverified batches are rejected.
- After SQL commits, the indexer writes embeddings and opaque row IDs to a Chroma collection specific to the client UUID and embedding model. A failed index write leaves the SQL records intact. Pending writes are retried every minute.
- LangGraph interprets the question, retrieves candidates and calculates a verified answer. Graph retrieval follows bill-to-party and bill-to-document relationships, then ranks related bills using those connections, vector rank and literal matches. Up to five supporting bills are linked to PDFs. Totals cover **all** matching records.
- The model supplies a typed filter plan. The server controls the ORM queries and renders amounts from MySQL. No web search, free-form SQL or general-answer tool is available. For notes the server checks that a proposed quote appears verbatim in a retrieved passage. Missing evidence triggers one more retrieval attempt. Unsupported questions may receive no answer.
- With no key, template imports, labeled vouchers, text notes and sample PDFs work locally. Search uses hashed word vectors and a limited English query parser. Scans and flexible document extraction require OpenAI. Review the displayed filters when interpreting a result.

An as-of question applies payment and dispute changes through the requested date. A month or year typically filters the issue date, due date for due queries, or settlement date for payments. The dashboard shows outstanding balances and gross amounts issued by month. Overdue means strictly past the due date. The due list includes today. Opening a dispute does not remove the amount from the unpaid balance. Recurring dates are projections. They do not create new invoices or charge cards.

After changing embedding models or restoring MySQL without its vector store, stop the server and run a rebuild. The client filter is optional.

```sh
python manage.py reindex --full --client 1
python manage.py purge_demos
```

## Bill previews and PDF downloads

Open any bill row to preview a sales invoice or a supplier bill, then choose **Download PDF**. Each PDF uses the recorded description and total as a single charge. The ledger does not store separate product prices, tax rates or bank details. Payments reduce the balance due. An open dispute stays in that balance and the PDF identifies the disputed and undisputed portions.

PDF links in chat use the date of the answer for payment status, settlements and disputes. Demo exports are marked **Demo copy**. Both workspaces use the same A4 templates.

## Financial statements and register

In **Reports**, select a financial year by its start date. The first page of each statement PDF is a two-sided summary. The following pages show the individual transactions, including repeated payments against the same bill. The register opens directly to the table. Each row identifies the date, recorded time, reference, transaction type, party or journal memo, debit account, credit account and amounts.

| Report | Entries included |
| --- | --- |
| Trading account | Sales, purchases and stock movements during the year. |
| Profit and loss account | Sales and purchases behind gross profit or loss, other income and expenses. |
| Balance sheet | Opening balances by account, then all movements during the year. Earlier income and expenses carry into retained earnings. |
| Debit and credit register | Each bill, receipt, payment and journal adjustment in the selected year, including settlements against older bills. |

**Total posted** sums the amounts in each entry column. The summary calculates the financial result or closing position. Payments affect cash and the open balance. Disputes and subscription purchases do not create ledger entries.

**CSV** downloads the same entry rows in UTF-8 with separate debit and credit columns. The file omits subtotal and total rows so it can be summed directly. The existing PDF endpoint is `/reports/<year>/<kind>/`. Add `csv/` for CSV. Valid kinds are `trading`, `profit`, `balance` and `journal`.

Imports accept local ISO timestamps in `issued` and `paid_on` or separate time fields. For explicit midnight in Excel use a time column, since a date cell can also read as midnight. Payments entered in the app use the server's configured local time. Admin journal entries accept an optional time. Missing times appear as a dash in PDFs and a blank CSV cell. Run `python manage.py migrate` on existing installations to add these fields.

These are management reports based on the records entered. They cannot infer opening capital, inventory valuation, depreciation, taxes or transactions missing from the documents. Supply appropriate entries through **Journal entries** and reconcile the output before financial use. Journal adjustments affect statements only. Customer-level balances come from bills and their dated events.

## Stripe Checkout

Payment is a one-time plan purchase. Add `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and the externally reachable `SITE_URL` to `.env`, then restart. Use Stripe test mode first. The server builds prices from the database. Supported plan currencies are INR, USD, EUR, GBP, CAD, AUD, SGD, NZD and AED.

Register `/stripe/webhook/` for the following events.

- `checkout.session.completed`
- `checkout.session.async_payment_succeeded`
- `checkout.session.async_payment_failed`
- `checkout.session.expired`
- `payment_intent.payment_failed`

For local testing, use `stripe listen --forward-to http://127.0.0.1:8000/stripe/webhook/` and set the listener's signing secret. The [Stripe fulfillment guide](https://docs.stripe.com/checkout/fulfillment) explains webhook delivery. Only a signed, paid Checkout session matching the stored session ID, amount and currency assigns a plan. A return URL cannot grant access. Event IDs are deduplicated and a late failure cannot downgrade a paid purchase. Check **Payments** and **Payment events** in Django admin. A purchase does not override manual deactivation.

## Tests and operations

```sh
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

The Django suite requires permission to create and drop a separate `test_managebills` database. It uses temporary Chroma directories, synthetic SDK responses and locally signed Stripe fixtures. No paid API calls are needed. The optional browser test requires Google Chrome, a running local server with the key unset, and `python -m pip install playwright`. Run `python scripts/browser_test.py`.

| Path | Purpose |
| --- | --- |
| `config/` | Django settings, routes, FastAPI and maintenance tasks |
| `ledger/models.py`, `ledger/migrations/` | MySQL schema and constraints |
| `ledger/views.py`, `ledger/access.py`, `ledger/admin.py` | Authenticated operations, session isolation and administration |
| `ledger/payments.py` | Stripe Checkout and signed payment events |
| `ledger/services/imports.py`, `ai.py`, `vectors.py` | Extraction, batch validation and indexing |
| `ledger/services/assistant.py`, `books.py`, `reports.py` | Retrieval, ledger math and PDF generation |
| `ledger/services/journal.py`, `register.py` | Double entries, CSV exports and paginated debit and credit tables |
| `ledger/services/invoices.py`, `accounts.py`, `samples.py` | Bill PDFs, two-sided statements and sample documents |
| `templates/`, `static/` | HTML, CSS, jQuery, Chart.js, Lucide and Inter |
| `ledger/tests/`, `scripts/` | Automated tests and browser checks |
| `var/` | Private runtime data excluded from Git |

The handwritten account PDFs embed [Kalam](ledger/fonts/OFL.txt) by Indian Type Foundry. Bill PDFs embed [Inter](ledger/fonts/inter/OFL.txt) in regular and bold weights. Both fonts use the SIL Open Font License. The bundled frontend dependencies are served locally. Their licenses are in `static/vendor/`. Django supplies jQuery.

For HTTPS deployments, set the public HTTPS origin in `SITE_URL`, update `ALLOWED_HOSTS` and set `SECURE_HSTS_SECONDS` after verifying HTTPS works. Review `python manage.py check --deploy`, use HTTPS, a private database user, request throttling for login and demo routes, spending controls, encrypted backups, monitoring and an appropriate data retention policy. This configuration targets a single local application process.
