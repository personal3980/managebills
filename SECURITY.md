# ManageBills security checklist

See [setup and recovery](README.md) before changing credentials, installing a seed or moving databases. The local profile binds to loopback. Only the public Compose profile is designed to serve other networks.

The optional [HTTPS preview](README.md#temporary-https-preview-on-ec2) is a public test site. It keeps hosted transport and database protections, allows image/audio CAPTCHA and unverified email for testing, and rejects live payment keys. Use only test data. Launch without `--preview` for live traffic.

## Findings and controls

| ID | Control | What to verify |
| --- | --- | --- |
| 01 | OpenAI credential | Owner action pending. Replace the disclosed credential, revoke the old one, review usage and separate environments. Do not send secrets through chat. |
| 02 | Public transport | Caddy redirects port 80 to HTTPS on 443. Production requires secure cookies, HSTS and trusted hosts. Verify public DNS and certificate issuance on the target host. |
| 03 | Database passwords | Independent project credentials. Root has no place in the web service. Existing hosts need account rotation before switching configuration. Shared native MySQL administration remains the host owner's responsibility. |
| 04 | Payment separation | Access records capture the payment environment. Historical sandbox purchases cannot grant production access. Keep installations separate. |
| 05 | Staff permissions | Activation and deactivation require change permission on the action and handler. Each change is logged. |
| 06 | Login abuse | MySQL rate counters cover account and network attempts. Sign-in and account creation require one-use CAPTCHA tickets. Production verifies Cloudflare Turnstile results server-side. Configure both keys and restrict the widget hostname. |
| 07 | Admin MFA | A verified TOTP device is mandatory. Enroll each staff member from a trusted terminal before using admin. |
| 08 | Demo costs | A signed anonymous identity shares the $0.20 allowance. Daily network and global limits cover new identities. Anonymous sessions cannot establish unique people. |
| 09 | Customer costs | Per-plan day and month allowances and a shared ceiling apply to chat, extraction, indexing and voice. Monitor pricing changes and provider-side spend. |
| 10 | Uploads | Both import paths share capacity controls. Parsing has size, time and concurrency limits. In production an unavailable scanner blocks uploads. |
| 11 | Database exports | Authenticated encryption protects SQL snapshots and seeds. Keep a separate protected copy of BACKUP_KEY. |
| 12 | Least privilege | Separate Docker roles handle runtime, schema migration and backup. Runtime grants exclude schema changes. |
| 13 | Database transport | Docker requires encrypted transport. Clients validate the internal server certificate. A private Unix socket serves the local native setup. |
| 14 | Demo retention | Guest access expires after 30 minutes. Scheduled cleanup removes active records and vectors. New binary logging is disabled on standalone Docker MySQL. Previously written logs, shared native server policies and external storage remain separate. |
| 15 | Provider privacy | The privacy page describes OpenAI, voice, payments and retention. Review provider agreements, account retention settings and local obligations before processing customer documents. |
| 16 | Sessions | Server-side inactivity and maximum lifetime checks also protect FastAPI ledger reads. |
| 17 | Email verification | Production checkout requires a short-lived single-use code. Test SMTP delivery on the target deployment. |
| 18 | Webhooks | Configure the same secret at Razorpay and the application. Signed callbacks, manual recovery and hourly production reconciliation are supported. |
| 19 | Payment reversals | Refund and dispute notifications fetch current provider data. Full refunds, open disputes and losses remove the affected entitlement without deleting records. |
| 20 | Audit trail | Security log events omit body data, passwords and query strings. Collect and retain Docker logs outside the application according to policy. |
| 21 | Browser policy | Nonces protect inline scripts. Razorpay resources are restricted to checkout. Check a sandbox checkout before switching production on. |
| 22 | Search privacy | Docker disables access logging with URL parameters. Check logging settings on any additional load balancer. |
| 23 | Container limits | CPU, memory, process counts and Docker log rotation are bounded. Monitor disk usage and capacity. |
| 24 | Container sources | Base and service images are pinned by digest. Rebuild and review image updates regularly. |
| 25 | Dependency integrity | Installation requires package hashes. Refresh them with the uv command in requirements.txt. |
| 26 | Release checks | [CI](.github/workflows/security.yml) runs tests and package and image audits. Address outstanding dependency advisories before release. |
| 27 | Startup safety | Production validates transport, hosts, secrets, database account, SMTP, scanning and payment environment. |
| 28 | Recovery | Encrypted daily backups are restore-checked. Optional offsite delivery requires a private S3 bucket, a scoped role and an independent recovery drill. |

## Before accepting live data

- Verify account-level controls in the real services, including the OpenAI key replacement, real email delivery, payment webhook delivery, storage encryption and offsite restore.
- Keep real data out of development, QA and demos. Protect the Docker host, volumes, private backup key and administrator devices.
- Review the dependency audit even if all functional tests pass. The local audit flagged ChromaDB, orjson and Pillow without reporting patched releases. Keep Chroma embedded and private. Decode untrusted uploads with the isolated reader and the production scanner enabled. These controls reduce exposure and do not resolve upstream advisories.
- Use a private reporting channel for security issues. Never include credentials or financial documents in an issue report.
