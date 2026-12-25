# ManageBills

ManageBills turns invoices, vouchers and spreadsheets into a client-specific MySQL ledger. It includes a Django administration site, a FastAPI dashboard endpoint, PDF exports, Razorpay Checkout and an assistant that answers questions and records income and expenses by text or voice.

## Start ManageBills

Start Docker Desktop in Linux container mode, or Docker Engine with a recent Docker Compose plugin. Run one command from the project folder. You do not need Python or MySQL on the host.

| Where | Command |
| --- | --- |
| macOS or Ubuntu, local access | `./start.sh` |
| Windows PowerShell or Command Prompt | `.\start.bat` |
| EC2 Ubuntu, access by public address | `./start.sh YOUR_EC2_PUBLIC_IP` |

**Moving an existing database?** Put its verified SQL backup in `var/docker-seed/mysql/initial.sql` **before the first launch**. Skip this for a new installation. The SQL backup is private and is excluded from the repository.

Both launchers create a missing `.env` from [example.env](example.env) with a random Django key and separate random MySQL passwords. They preserve existing settings, build the images, start MySQL and the web service, wait for health checks, then print the address and test plan count. Keep the generated `.env` with its database. Add your OpenAI or Razorpay credentials there when needed. Run the same launcher again after updates. If the executable bit was lost during transfer, use `sh start.sh`.

Open [ManageBills locally](http://127.0.0.1:8000/) or use the printed URL. On EC2, run `./start.sh YOUR_EC2_PUBLIC_IP` with the instance's IPv4 address or DNS name, without a protocol or port. Open `http://YOUR_EC2_PUBLIC_IP/`. Either launcher publishes host port 80 to container port 8000 when given a public host. This overrides the local `WEB_PORT` value and adds the supplied host to Django's allowed hosts. Use the same argument for subsequent deployments.

Make sure port 80 is free. Remove any old Compose override that publishes port 8000. If you set `DOCKER_SITE_URL`, check that it matches your public URL. For testing, allow inbound HTTP on TCP 80 from your IP in the EC2 security group. Keep TCP 8000 and MySQL private. Use HTTPS before entering credentials or financial data over a public network.

Use **Explore live demo** without an account. For a new installation, create your first administrator with `docker compose exec web python manage.py createsuperuser`. No default users or passwords are seeded.

### Choose the initial data before the first start

- **Existing local installation** — Finish pending imports and stop the native web server. Leave its MySQL server running. In the configured host Python environment, run `.venv/bin/python manage.py prepare_docker_seed` once. This uses the existing backup tool and a temporary restore to verify the snapshot. It leaves the source database in place. Skip this command if `var/docker-seed/mysql/initial.sql` already exists.
- **Existing verified backup** — Place a trusted ManageBills SQL backup at `var/docker-seed/mysql/initial.sql` with read access for the container's MySQL user. Protect the parent `var/docker-seed` directory with mode `0700`. The seed contains private account and business data. It is excluded from Git and the application image.
- **Fresh installation** — Leave the seed file absent. Django creates the schema and three test plans. The startup check counts existing test plans without replacing edited or deleted plans. To check again, run `docker compose exec web python manage.py bootstrap_books --status`.

The MySQL entrypoint reads the snapshot **only when the MySQL volume is first initialized**. The export excludes signed-in sessions, temporary demo workspaces and unfinished import jobs. Sign in again after moving. The app rebuilds search indexes from imported records. Later starts apply pending Django migrations and preserve edits, including removed plans. The original database and the Docker copy are independent.

### Docker Compose details

The images include MySQL 8.4, Python 3.12, the pinned Python packages, MySQL client tools and PDF fonts. Django, FastAPI and embedded Chroma run in a single web process. With a configured `.env`, the equivalent local startup commands are

```sh
docker compose up -d --build --wait
docker compose ps
```

| Service | Host on this computer | Container | Host port setting |
| --- | --- | --- | --- |
| [ManageBills](http://127.0.0.1:8000/) | `127.0.0.1:8000` | `web:8000` | `WEB_PORT` |
| ManageBills on EC2 | `0.0.0.0:80` | `web:8000` | Public host argument |
| MySQL | `127.0.0.1:3307` | `mysql:3306` | `MYSQL_HOST_PORT` |

The web container connects to `mysql:3306` as `managebills` using `MYSQL_PASSWORD`. Host connection settings stay available to the native installation on port 3306. The Docker root password defaults to `MYSQL_PASSWORD` when no override is set. Changing database credentials in `.env` after initialization does not change existing MySQL accounts.

```sh
docker compose stop                      # Stop both services
docker compose start --wait              # Restart existing containers
docker compose up -d --build --wait       # Apply code or configuration changes
docker compose logs --tail 50 web         # Inspect startup
docker compose exec web python manage.py test --noinput
```

Named volumes `mysql_data`, `chroma_data` and `backups` survive `stop` and `docker compose down`. Use `up` after `down`. **Avoid `docker compose down -v` and volume pruning** when keeping your data. Keep the same Compose project name to reuse those volumes. If the initial import fails, the MySQL health check blocks startup. Inspect `docker compose logs mysql` locally and preserve the volume before attempting recovery.

For a verified backup outside Docker, run the following. Store another protected copy off the machine. The initial seed never updates itself.

```sh
docker compose exec web python manage.py backup_books
mkdir -p -m 700 var/backups
docker compose cp web:/app/var/backups/. var/backups/
```

## Run without Docker

On a configured checkout, run the following from the project root.

```sh
source .venv/bin/activate
python -m uvicorn config.asgi:app --host 127.0.0.1 --port 8000
```

## Try the app

Open [ManageBills](http://127.0.0.1:8000/). Select **Explore live demo** for an isolated 30-minute workspace with 60 sample bills. No account is required. Use two independent browser profiles to try separate demos. Tabs in one profile share a session.

1. Open **Upload bills**. Use **Select** to load a sample directly or click its name to download it. Choose **Import file** to read a document, check the preview and select **Confirm import** to post it.
2. Search for **Bright Works** after importing the PDF. Open its row to download a bill, record a partial payment or open a dispute.
3. Ask **What is pending for Bright Works?** Then try **How much is overdue?**, **Show disputed amounts by party**, **What was outstanding as of 2025-03-31?** or **Show payments by month** using dates in your data.
4. Open **Reports**, select a financial year and choose **PDF** or **CSV** for a statement or the debit and credit register.

The five samples cover ten distinct bills. The PDF sales invoice creates an open receivable. The PDF payment voucher posts an expense and its settlement. The text voucher creates an unpaid expense. The CSV and Excel registers include partial payments, open disputes, recurring bills and an asset purchase. Sample amounts use the workspace currency. Each sample uses fixed bill references to prevent duplicate posting.

The 60 example bills are created once per guest workspace. Signed-in clients start with empty books. Only demos show sample files by default. Set `SHOW_SAMPLE_FILES=1` on a test installation to enable downloads for signed-in users too. **Confirming a sample import in a signed-in account changes its books.**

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

## Sign up and purchase

Select **Sign up & purchase** at the top right of the [sign-in page](http://127.0.0.1:8000/login/). Enter a business name, ledger currency, username, email address and password. The account is saved before checkout. Sign in again with the same username to resume an unfinished purchase at [Choose a plan](http://127.0.0.1:8000/purchase/). If checkout is unavailable, the account stays pending.

Select an active plan to pay once through Razorpay. The plan currency is separate from the currency used for bills. If confirmation is delayed, use **Check payment status**. Retrying the same plan and price reuses its existing order. Selecting a different plan replaces the previous checkout in ManageBills. A payment awaiting capture blocks a second purchase.

Docker seeds Starter (INR 499), Professional (INR 999) and Business (INR 1,999) on a fresh install. To add missing examples manually, run `python manage.py seed_test_plans`. Existing plans remain unchanged. All three are marked **Test only**. Guests can preview them in the demo with payments disabled. Signed-in customers see these plans and sandbox payments only with a configured Razorpay test key pair. Live and unconfigured checkouts hide them. Create regular plans in **Admin → Plans** for live sales.

Admin can filter clients by **Requires purchase**. Existing clients and accounts created directly by admin keep their original access rules. Manual deactivation always blocks workspace access. Demo records stay separate from new accounts.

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

### Review and corrections

The browser reads files in the background. **Imports** shows progress, pending reviews, posted documents, cancelled uploads and downloadable errors. Review every page against the source, especially the record count, issuer, buyer, dates, currency, payments and any warnings. You can correct the party, bill number, dates, direction, account and totals before confirmation. Changing direction requires a compatible account. Unreconciled item amounts require a corrected source. Discard a review to leave the ledger unchanged.

A sales invoice addressed to your business belongs in payables. The importer checks the named issuer and buyer against the workspace, then highlights uncertain or corrected roles. Confidence labels describe the evidence available to the app. They are not statistical probabilities. A sample PDF mixed with additional pages and a labeled text file with repeated bill fields are rejected as a batch. Split these files before uploading. Unknown columns in the standard register are rejected. The payment column accepts either `paid` or `payment`. Recalculate and save Excel formulas so their values can be read.

A duplicate document or conflicting bill rolls back the entire batch. The original upload is processed in memory. MySQL stores document metadata, normalized bills, payments, disputes and text passages for supporting notes. A text voucher can contain one labeled field per line. Review the imported values against the originals you keep.

The importer reads spreadsheets in batches of 30 rows, PDFs in up to six-page sections and long text in sections of 16,000 characters. One or two sections run sequentially. For larger jobs a supervisor assigns independent sections to up to four workers, preserves their order, validates all sections and commits once. The server handles two background imports at a time and accepts up to eight running and queued jobs. Only extracted fields and supporting notes are retained for review. Reviews expire after 24 hours or when the demo expires. An interrupted read is marked failed after an hour without progress. Resubmit its source file. Large batches continue indexing in the background. Split files at invoice boundaries when a single invoice could span sections. The spreadsheet path expects one bill per row.

## Record income and expenses by text or voice

Use the **AI assistant** on the dashboard or open it from the menu. The same controls work in an isolated demo. Type a message, or select the microphone, allow access, speak and press **Stop and send**. The × button discards the recording.

| Example | What happens |
| --- | --- |
| “I spent ₹250 on lunch at Cafe Sage yesterday” | Prepares a payment voucher for lunch |
| “I received 5000 from Mira for consulting” | Prepares a receipt voucher for consulting |
| “How much did I spend on lunch yesterday?” | Searches the current workspace and links the matching vouchers |

Review the type, amount, description, party, date and time. Check the spelling of spoken names. Correct any field, then select **Save entry** or type or say “Save entry”. Select, type or say “Cancel” to discard the draft. Only one draft is active per session. Starting a new entry replaces it. A draft expires after 15 minutes or when workspace access ends.

With server transcription, the assistant shows the active microphone and an input meter while recording. If the meter stays flat, check that the microphone is unmuted. When Chrome provides several inputs, choose a different microphone below the message box in **AI assistant**. This choice applies to the current page, including its dashboard, and leaves your system settings unchanged.

Each entry represents one amount already paid or received in the workspace currency. Use digits for the most reliable results. Dates can be “today”, “yesterday”, `YYYY-MM-DD` or `DD/MM/YYYY`. The date defaults to today. The time defaults to the current local time for today and stays blank for earlier dates. Closed periods and future transactions are blocked. For a payment against a bill already in the ledger, open that bill and use **Record payment**.

Saving creates a voucher and a matching settlement together. It updates cash and profit, leaves no new outstanding balance, and makes the voucher available for PDF download, search and reports. No money moves through a payment gateway.

Voice input requires HTTPS or localhost and microphone permission. The recording stops after 45 seconds and is limited to 5 MB. Messages are limited to 600 characters. With `OPENAI_CHAT_API_KEY` configured, ManageBills sends the recording to OpenAI using `OPENAI_TRANSCRIPTION_MODEL` (default `gpt-4o-mini-transcribe`). The application retains the transcript in the chat session and does not save an audio file. Without a key, compatible browsers can use their built-in speech recognition, which may send audio to the browser provider. Typing is always available. Simple entries are parsed locally. OpenAI can interpret more complex phrasing such as amounts in words.

## Demo AI spending limit

Each anonymous browser has a **US$0.20 OpenAI allowance for its 30-minute demo**. A signed, HTTP-only cookie shares the allowance across tabs and repeat visits until the original deadline. It cannot open a workspace. Signing out and returning creates separate books with the remaining allowance. Clearing cookies or using a different browser creates a new anonymous identity. Signed-in clients are outside this limit.

MySQL reserves the maximum request cost before each paid call, including initial indexing, retries, background imports, chat, transcription and search. The app refunds unused credit when OpenAI reports usage. Timeouts and missing usage retain the full reservation. A large request can be declined before the last cent is spent. The demo shows a warning and keeps bills, reports, exports and local entries available. Unfinished indexing never rolls back a saved entry.

The rates in [demo_budget.py](ledger/services/demo_budget.py) cover the configured defaults at standard pricing. The app uses [input token counts](https://developers.openai.com/api/docs/guides/token-counting) including files and schemas, limits generation and disables implicit cache writes in demos. Update the rates and bounds when [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [transcription limits](https://developers.openai.com/api/docs/models/gpt-4o-mini-transcribe) or [embedding rates](https://developers.openai.com/api/docs/models/text-embedding-3-small) change. An unpriced model is blocked for demo requests. Expired allowances are purged with the demo and excluded from verified backups.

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

Use `FY 2025-26` for the fiscal year beginning in 2025, or `2025` for the calendar year. “Paid on” measures settlements that day. “Paid as of” includes earlier payments. Payment statistics use individual transactions. “Disputes in May” measures cases opened that month, “resolved in May” uses the resolution date, and “as of” shows open cases at the cutoff. Ask about gross profit, P/L or the balance sheet for a period to run the same accounting calculations as Reports. The last 12 exchanges remain in the workspace session for follow-up questions.

The **Future bills** panel holds unissued bills separately. Search and status filters apply to the current table and chart. The cards always show workspace totals. Dispute charts use open disputed amounts by bill issue month. The recurring forecast shows the open balance on the initial installment and scheduled amounts on subsequent dates. A payment forecast defaults to payables. Request collections for receivables.

## Bill previews and PDF downloads

Open an issued bill and choose **Download PDF** for a reconstructed ledger copy. New itemized imports keep quantities, prices, line amounts, total discount, total tax, document type and a source reference. The total must equal the sum of the line amounts plus tax less discount. Older records and summary-only files print the stored description and total. Item details cannot be reconstructed from an earlier total alone. The original file remains with the uploader.

PDFs use the bundled fonts and, where needed, a Unicode TrueType fallback. For Japanese text on macOS the app looks for Arial Unicode. Set `PDF_FALLBACK_FONT` to a compatible TTF with the required glyphs on other hosts. Verify a sample export for your script and font. The fallback for large amounts and currencies unsupported by the currency converter uses English cardinal numbers and the currency unit or code.

Use bill details to see payments, dispute amounts, opening dates, reasons and corrections. Resolve a case by its number or explicitly confirm resolution of all cases. Payments reduce the balance due. An open dispute stays in that balance and the PDF identifies the disputed and undisputed portions.

PDF links in chat use the date of the answer for payment status, settlements and disputes. Demo exports are marked **Demo copy**. Both workspaces use the same A4 templates.

### Audit and period controls

Use **Reverse payment** with a reason to offset a mistaken settlement. Resolve disputes and reverse active payments before using **Void bill**. Both actions post equal and opposite entries on the correction date. Historical balances before that date remain available. Use a new reference for a replacement bill, since the original reference stays reserved. Review corrections under **Imports** or **Operations** in admin. Posted manual journals are immutable. Record a correcting journal with the debit and credit swapped and the original journal number in its memo.

A posted bill or journal locks the workspace currency. In admin, set **Closed through** to the final day of a completed financial year to prevent backdated postings. Closing a year is permanent and freezes its fiscal boundaries. Later corrections use open dates.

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

Explicit timezone offsets are converted to the configured local timezone. Conflicting timestamp fields and payments earlier than issuance are rejected. Imports accept local ISO timestamps in `issued` and `paid_on` or separate time fields. For explicit midnight in Excel use a time column, since a date cell can also read as midnight. Payments entered in the app use the server's configured local time. Admin journal entries accept an optional time. Missing times appear as a dash in PDFs and a blank CSV cell. Run `python manage.py migrate` on existing installations to add these fields.

These are management reports based on the records entered. They cannot infer opening capital, inventory valuation, depreciation, taxes or transactions missing from the documents. Supply appropriate entries through **Journal entries** and reconcile the output before financial use. Journal adjustments affect statements only. Customer-level balances come from bills and their dated events.

## Razorpay Checkout

ManageBills uses [Razorpay Standard Checkout](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/) for one-time plan purchases. The included sample plans are priced in INR. Payments are disabled in anonymous demos. A workspace owner can purchase a first plan from **Sign up & purchase** or change plans in **Plan & billing**.

### Local test setup

1. Finish signing up in the [Razorpay Dashboard](https://dashboard.razorpay.com/). Select **Test Mode**, open **Account & Settings → API Keys** and [generate a test key pair](https://razorpay.com/docs/payments/dashboard/account-settings/api-keys/).
2. Set `RAZORPAY_KEY_ID` to the ID beginning with `rzp_test_` and set `RAZORPAY_KEY_SECRET` to its matching secret in the private `.env`. Keep both out of source control. Only the public key ID goes to Checkout. Dashboard passwords are separate from application credentials.
3. Run `python manage.py migrate` and `python manage.py seed_test_plans`, then restart the server. If either credential is missing, checkout stays disabled. Keep test orders in a separate database from production. Test purchases can unlock workspaces in the database where they are made.
4. Sign up locally and choose a test plan. Use the [Razorpay test payment methods](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/) to simulate a success and a failure. Check **Admin → Payments** and **Payment events** for order IDs, payment IDs, status and event history. Choose **Check payment status** to fetch a payment after an interrupted checkout.

The server creates orders from stored plan prices in the currency’s smallest unit. Supported plan currencies are INR, USD, EUR, GBP, CAD, AUD, SGD, NZD and AED. Availability depends on the merchant account. ManageBills verifies the checkout signature against the saved order ID, retrieves the payment from Razorpay and checks the order, currency and amount. Only a captured payment activates the plan. Authorization alone leaves it awaiting capture. Use automatic capture in your Razorpay account or capture authorized payments there.

### Webhooks and recovery

The local checkout can confirm payments through the signed browser response and server API. For asynchronous updates, add a [webhook](https://razorpay.com/docs/webhooks/validate-test/) in the same dashboard mode with a public HTTPS URL ending in `/razorpay/webhook/`. Razorpay cannot deliver directly to localhost. Choose a separate random webhook secret, save it in both the dashboard and `RAZORPAY_WEBHOOK_SECRET`, and restart the app. Subscribe to `payment.authorized`, `payment.captured` and `payment.failed`. The endpoint rejects unsigned data and stays disabled without a webhook secret.

Run `python manage.py reconcile_payments` to check outstanding orders after an outage. Duplicate deliveries are safe. Late failures cannot reverse a paid order, and late captures cannot replace a more recent paid plan. Manual deactivation is preserved. Historical gateway references remain in the database for audit and are excluded from reconciliation.

## API compatibility

Send a form field named `question` to `POST /chat/` for both questions and entries. If the response includes a `draft`, show its fields for review. After confirmation, send `action=save` and `draft_id` from `draft.id` to the same endpoint. Optional edits are `category`, `amount`, `description`, `party`, `day` and `clock`. Use `action=cancel` with the same ID to discard the draft. An expired or replaced draft returns HTTP 409.

With server transcription enabled, send a single multipart file named `audio` to `POST /chat/voice/`. The response contains only the transcript in `text`. Submit that text through the same chat flow. Requests require the active workspace session and a CSRF token.

The browser submits `POST /upload/` with `file` and `review=1`. Poll `GET /imports/<id>/` and post `confirm=yes` with optional JSON `changes` keyed by zero-based row number, or post `action=cancel`. Older integrations omitting `review` may post exact validated templates immediately. AI reads and uncertain role matches always require review through the HTTP interface. A 202 response indicates a pending job. Keep the same session and send a CSRF token on writes.

For bill updates, supply a fresh UUID in `request_id` for each intended action. Reuse it for retries only. Legacy clients without an ID receive a stable identifier for identical fields on that bill. Use explicit IDs to make two intentional payments of the same amount. The ledger API returns money as decimal strings, including card and chart values.

## Database recovery

Run `python manage.py backup_books` for a verified SQL dump in `var/backups` or pass `--directory` with a private location. For daily backups set `BACKUP_DIRECTORY` to an absolute path on one ASGI instance. The scheduler checks hourly for a verified dump for the current UTC date. Automatic backups are off by default.

The command requires the MySQL client and mysqldump on PATH and permission to create and drop temporary databases. It copies a consistent snapshot, excludes session data, demo workspaces and unfinished reviews, then restores the resulting SQL to another disposable schema and compares table counts. It publishes the dump only after the checks pass. Dumps contain confidential information including password hashes. Use private encrypted storage, monitor free space and manage retention separately.

For recovery, stop writes, restore the selected file with `mysql new_empty_database < backup.sql`, point a separate installation at that database, run migrations and verify balances and users. Run `python manage.py reindex --full` with a fresh Chroma path before switching over. Restoring directly over a running database can lose newer entries.

## Tests and operations

```sh
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
node --test scripts/voice.test.js
```

The voice control tests use Node.js 20 or later and simulate the microphone and transcription service. They require no audio device or API key.

The Django suite requires permission to create and drop a separate `test_managebills` database. It uses temporary Chroma directories, synthetic SDK responses and locally signed Razorpay fixtures. No paid API calls are needed. The optional browser test requires Google Chrome, a running local server with the key unset, and `python -m pip install playwright`. Run `python scripts/browser_test.py`. Set `SITE_URL` to override the local test origin.

| Path | Purpose |
| --- | --- |
| `config/` | Django settings, routes, FastAPI and maintenance tasks |
| `ledger/models.py`, `ledger/migrations/` | MySQL schema and constraints |
| `ledger/views.py`, `ledger/access.py`, `ledger/admin.py` | Authenticated operations, session isolation and administration |
| `ledger/payments.py`, `ledger/razorpay.py` | Razorpay Checkout and signed payment events |
| `ledger/services/imports.py`, `jobs.py`, `ai.py`, `vectors.py` | Extraction, batch validation and indexing |
| `ledger/services/entries.py`, `voice.py`, `static/assistant.js`, `static/voice.js` | Typed and spoken messages, draft review and voucher posting |
| `ledger/services/assistant.py`, `questions.py`, `books.py`, `actions.py`, `reports.py` | Retrieval, ledger math and PDF generation |
| `ledger/services/journal.py`, `register.py` | Double entries, CSV exports and paginated debit and credit tables |
| `ledger/services/invoices.py`, `accounts.py`, `samples.py` | Bill PDFs, two-sided statements and sample documents |
| `templates/`, `static/` | HTML, CSS, jQuery, Chart.js, Lucide and Inter |
| `ledger/tests/`, `scripts/` | Automated tests and browser checks |
| `var/` | Private runtime data excluded from Git |

The handwritten account PDFs embed [Kalam](ledger/fonts/OFL.txt) by Indian Type Foundry. Bill PDFs embed [Inter](ledger/fonts/inter/OFL.txt) in regular and bold weights. Both fonts use the SIL Open Font License. The bundled frontend dependencies are served locally. Their licenses are in `static/vendor/`. Django supplies jQuery.

For HTTPS deployments, set the public HTTPS origin in `SITE_URL`, update `ALLOWED_HOSTS` and set `SECURE_HSTS_SECONDS` after verifying HTTPS works. Keep `SECURE_HSTS_INCLUDE_SUBDOMAINS` and `SECURE_HSTS_PRELOAD` off unless the domain operator has confirmed the corresponding HTTPS policies. Review `python manage.py check --deploy`, use HTTPS, a private database user, request throttling for login and demo routes, spending controls, encrypted backups, monitoring and an appropriate data retention policy. This configuration targets a single local application process.
