# ManageBills

ManageBills turns invoices, vouchers and spreadsheets into a client-specific MySQL ledger. It includes a Django administration site, a FastAPI dashboard endpoint, PDF exports, Razorpay Checkout and an assistant that answers questions and records income and expenses by text or voice.

## Start ManageBills

Use Docker Desktop in Linux container mode or Docker Engine with current Compose v2.24.4 or later. On a fresh checkout, the launcher generates a private `.env`, TLS certificates, database credentials and a backup encryption key. Keep a protected copy of the key separately from the backups. Losing it makes them unreadable.

| Where | Command | Address |
| --- | --- | --- |
| macOS or Ubuntu | `./start.sh` | [Local app](http://127.0.0.1:8000/) |
| Windows | `.\start.bat` | [Local app](http://127.0.0.1:8000/) |
| EC2 with local test settings | `./start.sh bills.example.com --preview` | HTTPS with separate test data |
| EC2 after the production setup below | `./start.sh bills.example.com` | HTTPS on your own domain |

**Upgrading the original Docker installation** requires migrating its old accounts once. Skip this section if your current install already uses `mb_web`. Keep the original MySQL container running. Verify a current backup using the original version before switching. With the new code, the same Compose project and an installed Python environment, run `python docker/prepare_env.py`, then `python scripts/upgrade_docker.py`, then `./start.sh`. This rotates only project Docker credentials and encrypts the old SQL seed after validating the copy. Editing the password variables alone cannot change initialized MySQL accounts.

### Administrator access

For a fresh installation, create a staff administrator. For existing administrators, run only the enrollment command.

```sh
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py enroll_admin_mfa YOUR_ADMIN_USERNAME
```

Use a private terminal. Enter the administrator password, add the displayed setup key as a time-based entry in your authenticator app and confirm the six-digit code. Use the next code at [Django admin](http://127.0.0.1:8000/admin/). Each administrator needs a separate authenticator. Store recovery information securely. Enrollment refuses to replace an existing device. Restrict Docker and shell access to trusted operators.

### CAPTCHA on sign-in and account creation

CAPTCHA is required for customer sign-in, customer registration, admin sign-in, and the staff-only **Add user** and **Add client** forms. No public admin registration is available. Admin MFA and login throttling remain in effect. The standalone demo button is unchanged.

- **Local development and HTTPS preview** work with both Turnstile keys blank. Enter the six digits in the image, use the speaker for an audio version, or refresh the code without retyping the form. Each challenge expires after five minutes. A submission consumes it even when the answer or password is incorrect.
- **Live hosting** requires a [Cloudflare Turnstile widget](https://developers.cloudflare.com/turnstile/get-started/). In the [Cloudflare dashboard](https://dash.cloudflare.com/), create a Managed widget and allow only your production hostname. Save its site key in `TURNSTILE_SITE_KEY` and its private secret in `TURNSTILE_SECRET_KEY` in the server's private `.env`. Restart with the public hostname. Never put the secret in HTML or Git.
- The server validates the provider response, hostname, form action and browser-bound challenge, and rejects a replay. A failed verification or provider outage blocks the submission. The live service refuses to start with missing or standard test keys. Keep the client browser and server able to reach `challenges.cloudflare.com`.

CAPTCHA reduces automated submissions. It cannot guarantee that every user is human. Keep rate limits, email verification, MFA and AI spending caps active.

### Temporary HTTPS preview on EC2

Point the domain at EC2 and allow ports 80 and 443. Keep your local `ALLOWED_HOSTS` and `SITE_URL` values. The launcher sets the HTTPS origin and allowed hosts from the domain. Caddy handles certificates, redirects HTTP requests to HTTPS and forwards them to the app on private port 8000. Replace the example hostname with your own.

```sh
sudo ./start.sh bills.example.com --preview
```

Leave `EMAIL_HOST` and `DEFAULT_FROM_EMAIL` blank to skip email codes. Leave both Turnstile keys blank to use the image/audio CAPTCHA. Complete provider settings still enable those checks. For checkout, use a Razorpay test key pair or clear all three Razorpay fields. Live keys are rejected. On Windows use `.\start.bat bills.example.com --preview`.

The preview is reachable by anyone who can reach the domain. Use test data only. A configured OpenAI key can incur real charges. Use `BLOCK_AI=1` if you want to pause AI. HTTPS, admin MFA, throttling and upload scanning stay enabled.

Preview uses separate persistent MySQL, Chroma and backup volumes. It starts with test plans, skips the live seed and does not upload backups to S3. Preview accounts, including admins, stay in preview. Use the same flag for each preview start.

To go live, configure the credentials below and run `sudo ./start.sh bills.example.com` without the flag. The normal database and backups are used again. Keep the same Compose project name and preserve the database credentials and backup key. If this is the first live start, create a live administrator and plans.

### EC2 and production

Before the first build, check `df -hT /`, `lsblk`, `free -h` and `sudo docker system df`. For a small production deployment, start with **30 GiB of root storage and 8 GiB of RAM** and adjust for your data, backups and workload. [ClamAV alone recommends 3 to 4 GiB of RAM](https://docs.clamav.net/manual/Installing/Docker.html). The build, temporary files, compressed image layers and running database need space at the same time. The application image is built locally.

If Docker reports `no space left on device` while exporting the image, stop retrying. Inspect unused build cache with `sudo docker builder du` or `sudo docker system df`. If it is disposable, `sudo docker builder prune` prompts before clearing unused build cache. Keep the MySQL volumes. For a full EBS root disk, take a snapshot, [increase the EBS volume](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-modify-volume.html) and [extend the partition and filesystem if needed](https://docs.aws.amazon.com/ebs/latest/userguide/recognize-expanded-volume-linux.html). Check free space again before rebuilding.

**If Docker is running but the launcher stops**, run `docker compose version` and `docker info` as the deployment user. If Compose works and Docker reports permission denied on `/var/run/docker.sock`, check `sudo docker info`. If that succeeds, use `sudo ./start.sh bills.example.com` after completing production setup. This runs the launcher with elevated privileges, so use a trusted checkout. Keep `.env` private with `chmod 600 .env`. Do not make the Docker socket world-writable. Membership in the Docker group grants [root-level access](https://docs.docker.com/engine/install/linux-postinstall/).

**AppArmor and Snap Docker on Ubuntu.** If Python exits with `operation not permitted`, check the active daemon and the kernel log. The `certificates` service creates the internal MySQL certificates before the web server starts.

```sh
sudo docker info --format '{{.DockerRootDir}}'
sudo journalctl -k --since '15 minutes ago' | grep 'apparmor="DENIED"' | tail
systemctl is-active docker.service snap.docker.dockerd.service
```

If the log names `snap.docker.dockerd`, `no new privs` and `docker-default`, use a single [Docker Engine installation](https://docs.docker.com/engine/install/ubuntu/). Snap and the system Docker service can have separate images, containers and data volumes even when they use the same socket. Check which daemon holds your data and back it up before switching. Keep AppArmor and the container security settings enabled.

Point a DNS name at EC2, allow inbound TCP 80 and 443 and keep 8000, 3306 and 3307 private. The public Compose file routes HTTP to HTTPS through Caddy. The web process listens on port 8000 internally. The host argument now selects the secure public deployment and must be a DNS name with a valid certificate. Do not expose the local profile to the Internet. Use a separate production installation with its own credentials and database. Use an x86-64 EC2 instance for the official ClamAV container. Allocate memory for ClamAV, the application and MySQL. The local profile supports Apple Silicon.

1. Create a private `.env` from [example.env](example.env) in the production checkout. The launcher fills empty installation secrets. Keep it outside version control. Configure the two Turnstile keys as described above. Use a fresh OpenAI project key if enabling AI.
2. Configure `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL` for STARTTLS. Production requires email verification before first purchase. The local sandbox skips email delivery when there is no SMTP host.
3. Use live Razorpay keys and the matching live webhook secret, or leave all three fields blank to disable payments. Never promote the sandbox database. Add a live plan through admin.
4. Run `./start.sh bills.example.com` with your hostname. Caddy obtains and renews certificates. The upload scanner must be ready before files will be accepted. The production web service trusts forwarded headers only from the configured proxy address. If changing the dedicated proxy subnet, update both addresses in `docker-compose.public.yml`.
5. HSTS is enabled for the host. Enable `SECURE_HSTS_INCLUDE_SUBDOMAINS=1` and `SECURE_HSTS_PRELOAD=1` only after confirming all affected subdomains are permanently HTTPS-capable. Django will advise on these two optional flags when disabled. Check `docker compose exec web python manage.py check --deploy` and verify your real certificate, email delivery and webhook delivery.

### Initial data and persistence

A fresh database starts with three test plans, no default credentials and no example customer bills. Demo samples remain isolated. For migration, use `python manage.py prepare_docker_seed` on the source after configuring the backup role and key. Alternatively place a trusted encrypted snapshot at `var/docker-seed/mysql/initial.sql.enc` with its corresponding `BACKUP_KEY` in the destination environment. Keep the parent directory private. Never send your entire development environment to production.

Only a blank application schema accepts the authenticated seed. An interrupted restore blocks startup. Existing tables are preserved, pending migrations run automatically, and restored embeddings are rebuilt. Do not prune or delete the named volumes `mysql_data`, `chroma_data`, `mysql_ca`, `mysql_certs`, `backups` or `caddy_data`. Keep the same Compose project name. A normal stop retains all books.

| Service | Local binding | Public deployment |
| --- | --- | --- |
| Web | `127.0.0.1:8000` (WEB_PORT) | Private behind Caddy |
| MySQL | `127.0.0.1:3307` (MYSQL_HOST_PORT) | Private TLS connection |
| Caddy | Off | Ports 80 and 443 |
| ClamAV | Off | Private scanner |

The Docker runtime connects over verified TLS as `mb_web`. The single-use migration service and the scheduled backup service have separate credentials. The MySQL root password is separate. The single-node Docker database disables new binary logs to avoid retaining expired demo rows. This configuration does not provide replication or point-in-time recovery. Historical logs and any host snapshots have separate retention. Use encrypted EBS volumes on EC2.

```sh
docker compose stop
./start.sh
docker compose ps
docker compose logs --tail 50 web backup
docker compose exec web python manage.py bootstrap_books --status
docker compose run --rm --no-deps migrate python manage.py test
```

Use the host argument again when restarting public deployments. Include `--preview` on every preview restart.

## Run without Docker

On a configured checkout, run the following from the project root.

```sh
source .venv/bin/activate
python -m uvicorn config.asgi:app --host 127.0.0.1 --port 8000 --no-access-log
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
python -m pip install --require-hashes -r requirements.txt
python docker/prepare_env.py
```

For native development provision the `managebills` schema and dedicated application, migration and backup accounts. The web account needs SELECT, INSERT, UPDATE and DELETE on the application schema only. Use `MYSQL_SOCKET` for local Unix socket authentication or configure certificate verification through `MYSQL_CA`. The native socket setup supports `NATIVE_MIGRATOR_PASSWORD` and `NATIVE_BACKUP_PASSWORD` for `mb_migrate` and `mb_backup` CLI jobs. The migrator manages the application and test schemas. The backup account needs SELECT and SHOW VIEW plus rights on disposable `mb_restore_*` schemas. Docker provisions equivalent roles automatically. Leave unrelated server accounts unchanged.

```sh
python manage.py migrate
python manage.py createsuperuser
python manage.py enroll_admin_mfa YOUR_ADMIN_USERNAME
python -m uvicorn config.asgi:app --host 127.0.0.1 --port 8000 --no-access-log
```

Use the ASGI command above. It runs FastAPI, Django, static files and the maintenance loops on one origin. Django's standalone development server omits the dashboard API and scheduled cleanup. Run a single ASGI worker with this embedded Chroma configuration. Stop and restart the server after editing `.env`.

## Sign up and purchase

Select **Sign up & purchase** at the top right of the [sign-in page](http://127.0.0.1:8000/login/). Enter a business name, ledger currency, username, email address and password. The account is saved before checkout. Sign in again with the same username to resume an unfinished purchase at [Choose a plan](http://127.0.0.1:8000/purchase/). If checkout is unavailable, the account stays pending.

1. After signup and any required email verification, choose **Request admin approval**. This creates one pending request for the workspace owner. It does not create a payment or grant access.
2. Staff open **Admin → Billing → Purchase requests** or the dashboard alert. Open a request to approve or decline it. Staff need the **Can change purchase request** permission to decide and cannot approve their own requests. The decision, reviewer and time are recorded. Test and live approvals are separate.
3. The customer can use **Check approval status** or sign in again. A declined customer can contact support or request another review. The status appears in the app. The app does not send an approval email.
4. Once approved, select a plan to pay once through Razorpay. A confirmed capture opens the workspace. If confirmation is delayed, use **Check payment status**. Retrying the same plan and price reuses its existing order. Selecting a different plan replaces the previous checkout in ManageBills. A payment awaiting capture blocks a second purchase.

The plan currency is separate from the currency used for bills. Approval is for the customer's first checkout in that payment mode. Existing active customers can still change plans. Review older unfinished orders before upgrading. If a payment arrives without a valid first-purchase approval, staff should check the held charge in **Payments** before the customer tries again.

The public [Terms & Conditions](http://127.0.0.1:8000/terms/) and [privacy notice](http://127.0.0.1:8000/privacy/) are accessible before sign-in. Review the wording, update date and public contact details in `templates/terms.html` before publishing. The notices link to the terms at signup and checkout. They do not create a separate acceptance log.

Docker seeds Starter (INR 499), Professional (INR 999) and Business (INR 1,999) on a fresh install. To add missing examples manually, run `python manage.py seed_test_plans`. Existing plans remain unchanged. All three are marked **Test only**. Guests can preview them in the demo with payments disabled. Signed-in customers see these plans and sandbox payments only with a configured Razorpay test key pair. Live and unconfigured checkouts hide them. Create regular plans in **Admin → Plans** for live sales.

Admin can filter clients by **Requires purchase**. Existing clients and accounts created directly by admin keep their original access rules. Manual deactivation always blocks workspace access. Demo records stay separate from new accounts.

## Admin dashboard

Open [ManageBills Admin](http://127.0.0.1:8000/admin/) with an enrolled staff account. The Docker launcher applies migration `0015_purchase_request` on startup. For native Python run `python manage.py migrate` before starting the web server.

- **Dashboard** shows current permanent clients, clients by plan, payment totals, activity and orders needing review. The mode badge identifies the connected gateway. Select the reporting mode and currency separately. No demo workspaces are included.
- **Search** opens with Command+K or Ctrl+K. Look up a business, owner, plan, document, bill or Razorpay reference. Results respect staff permissions.
- **Reports** filters purchases by the order creation date in the application's time zone. The maximum custom period is 366 days. Net collections subtract confirmed refunds and lost disputes from captured amounts, before gateway fees. A subsequent refund updates the original order's period. The figures are not bank settlement reports. Use **Export CSV** for individual transactions or **Print / PDF** for the summary.
- **Payments** supports sorting, search and status filters. Select **Needs review** to find authorizations, disputed orders, payments captured after rejection and unresolved staff actions. Open a row to see the gateway timeline and review history. The register and exports use a single currency and mode at a time.

### Payment decisions

Assign **Can view payment** plus the specific permission needed in **Groups** or **Users**. The two additional permissions appear under **Payment review**. Viewing the gateway timeline requires **Can view payment event**. The audit log requires **Can view log entry**. Superusers have all these permissions.

| Control | Effect |
| --- | --- |
| Sync with Razorpay | Check the gateway for current payment or refund status. A verified capture can activate the purchased plan. |
| Approve | Requires `ledger.review_payment`. Captures the original amount of a bank-authorized order. Pending orders must first be authorized. Razorpay auto-capture can complete orders without a manual step. Use [manual capture settings](https://razorpay.com/docs/payments/payments/capture-settings/) if the business needs manual review. |
| Reject | Requires `ledger.review_payment`. Closes an unpaid checkout locally. It cannot void a bank authorization or return money. Any later capture is held for review without granting the plan. |
| Refund | Requires `ledger.refund_payment`. Sends a full or partial refund to the original payment method. A complete refund restores the previous eligible paid plan or requires a new purchase. Client books are preserved. |

Confirm the amount and provide a reason. Staff decisions record the operator, amount, time, reason and outcome. A timeout leaves an unresolved request. **Sync with Razorpay** before retrying. A refund retry reuses the original amount and [Razorpay idempotency key](https://razorpay.com/docs/api/refunds/create-normal/). Never start a second refund from a different system while the first is uncertain. Payment amounts, IDs and provider states cannot be directly edited.

## Manage clients

Open **Clients** in the admin sidebar. Select rows to reveal bulk actions.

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

Each anonymous browser has a **US$0.20 OpenAI allowance for its 30-minute demo**. A signed, HTTP-only cookie shares the allowance across tabs and repeat visits until the original deadline. It cannot open a workspace. Signing out and returning creates separate books with the remaining allowance. Clearing cookies or using a different browser creates a new anonymous identity. A separate network allowance defaults to $1 per UTC day, and the application-wide allowance defaults to $10 per UTC day. Set `DEMO_NETWORK_CENTS`, `GLOBAL_AI_CENTS` or `BLOCK_AI=1` and restart. Each plan has configurable daily and calendar-month limits in US cents. Defaults are $2 and $20 per client, including clients without a plan. Limits are local estimates at the supported rates. Keep provider-side limits in place too. An anonymous browser cannot establish unique human identity.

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

Run `python manage.py reconcile_payments` to check outstanding orders after an outage. Production automatically checks recent orders hourly. Duplicate deliveries are safe. Late failures cannot reverse a paid order, and late captures cannot replace a more recent paid plan. Manual deactivation is preserved. Historical gateway references remain in the database for audit and are excluded from reconciliation.

## API compatibility

Send a form field named `question` to `POST /chat/` for both questions and entries. If the response includes a `draft`, show its fields for review. After confirmation, send `action=save` and `draft_id` from `draft.id` to the same endpoint. Optional edits are `category`, `amount`, `description`, `party`, `day` and `clock`. Use `action=cancel` with the same ID to discard the draft. An expired or replaced draft returns HTTP 409.

With server transcription enabled, send a single multipart file named `audio` to `POST /chat/voice/`. The response contains only the transcript in `text`. Submit that text through the same chat flow. Requests require the active workspace session and a CSRF token.

The browser submits `POST /upload/` with `file` and `review=1`. Poll `GET /imports/<id>/` and post `confirm=yes` with optional JSON `changes` keyed by zero-based row number, or post `action=cancel`. Older integrations omitting `review` may post exact validated templates immediately. AI reads and uncertain role matches always require review through the HTTP interface. A 202 response indicates a pending job. Keep the same session and send a CSRF token on writes.

For bill updates, supply a fresh UUID in `request_id` for each intended action. Reuse it for retries only. Legacy clients without an ID receive a stable identifier for identical fields on that bill. Use explicit IDs to make two intentional payments of the same amount. The ledger API returns money as decimal strings, including card and chart values.

### Payment and account safeguards

Subscribe to the capture, authorization and failure events above, `refund.processed` and all `payment.dispute.*` events. Signed events are checked against the provider. Partial refunds retain access. Full refunds, lost disputes and open or unresolved disputes suspend the affected purchase. A won dispute restores it. An earlier eligible purchase can still grant access. Review closed disputes manually. Books remain stored. Existing sandbox entitlements are marked on migration and are valid only in sandbox mode.

## Database recovery

Docker's backup service makes a verified, encrypted backup daily. To create and copy one now, run

```sh
docker compose exec backup python manage.py backup_books --directory /app/var/backups
mkdir -p -m 700 var/backups
docker compose cp backup:/app/var/backups/. var/backups/
```

The backup restores a scratch copy to check counts and omits demo books, sessions, pending imports and pending verification codes. For an optional private offsite copy, set `BACKUP_S3_BUCKET` and `AWS_DEFAULT_REGION`. Provide an EC2 role limited to uploading to the bucket's `managebills/` prefix. Enable bucket versioning, public-access blocking and your retention policy. The hourly service retries unsent encrypted snapshots. Keep the encryption key in separate protected storage. Monitor free space and backup logs. Files are never automatically deleted by this installation.

For recovery, start a separate blank installation using the encrypted seed procedure above. Verify all accounts, totals and search indexes before directing users to the recovered site. Avoid overwriting a running database. For native backups run `python manage.py backup_books` with the backup role.

## Security operations

See the [security review and deployment checklist](SECURITY.md) for the status of each finding.

Normal sign-ins have an eight-hour lifetime, with a 30-minute inactivity timeout and a 15-minute admin timeout. Shared database counters limit login, signup, verification, demos, queries, uploads, voice and checkout requests. Authentication, administrator actions and downloads emit metadata-only audit events. The default server suppresses access logs containing search strings. Configure protected log collection and retention externally. Privacy details are at `/privacy/`.

Uploads are limited to 5 MB, 120 PDF pages, 30 workbook sheets, 100 chunks and 24 MB of serialized intermediate data. Decoding runs in a process with a 25-second timeout and Linux memory and CPU limits. Audio duration is measured server-side. The production scanner fails closed. The dependency lock includes hashes. The security workflow runs the application tests and dependency and image checks on pushes, pull requests and a weekly schedule. Review findings before releases.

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
| `ledger/console.py`, `ledger/payment_review.py`, `templates/admin/` | Admin dashboard, reports and payment decisions |
| `ledger/services/imports.py`, `jobs.py`, `ai.py`, `vectors.py` | Extraction, batch validation and indexing |
| `ledger/services/entries.py`, `voice.py`, `static/assistant.js`, `static/voice.js` | Typed and spoken messages, draft review and voucher posting |
| `ledger/services/assistant.py`, `questions.py`, `books.py`, `actions.py`, `reports.py` | Retrieval, ledger math and PDF generation |
| `ledger/services/journal.py`, `register.py` | Double entries, CSV exports and paginated debit and credit tables |
| `ledger/services/invoices.py`, `accounts.py`, `samples.py` | Bill PDFs, two-sided statements and sample documents |
| `templates/`, `static/` | HTML, CSS, jQuery, Chart.js, Lucide and Inter |
| `ledger/tests/`, `scripts/` | Automated tests and browser checks |
| `var/` | Private runtime data excluded from Git |

The handwritten account PDFs embed [Kalam](ledger/fonts/OFL.txt) by Indian Type Foundry. Bill PDFs embed [Inter](ledger/fonts/inter/OFL.txt) in regular and bold weights. Both fonts use the SIL Open Font License. The bundled frontend dependencies are served locally. Their licenses are in `static/vendor/`. Django supplies jQuery.
