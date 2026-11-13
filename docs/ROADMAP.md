# Production roadmap

Planning date: 30 October 2026. This is an operations system for the owner's two pumps. It is not production ready. The owner asked for the system to be running in December 2026; treat December as a target for a controlled pilot only if the release gates pass, not as a production promise. Milestones are evidence based, not a percentage inferred from test count.

## Current checkpoint (30 October 2026)

- The last recorded code and hosted-CI checkpoint is `78bfa27` on `dev`: G0 passed with 168 Django tests, 5 release-manifest tests, both synthetic station rehearsals, and all three hosted CI jobs. The commits after that checkpoint are documentation updates; no release tag or production release exists.
- The repository currently has uncommitted edits in `pump/day_close.py`, `pump/control_views.py`, the daily-close template, and two test files. They make daily closing owner-only. These edits have not been recorded in the release-gate evidence, so treat them as development work pending focused tests and fresh CI.
- G1 is still in progress. The code has a daily close submission/review/close/reopen flow, saved report snapshots and fingerprints, audit events, and database locks for closed business dates. Remaining accounting work includes enforcing the complete agreed shift workflow, cash custody and disputes, retained change, and bank/payment reconciliation under retries and concurrent writes.
- The README and verification notes describe additional implemented foundations, including cash/bank records, normalized payment evidence imports, debtor ageing, tank quality observations, salary/advance handling, and shortage recovery. Their presence and unit-test coverage do not pass the production gates or replace owner acceptance against actual pump records.
- The VM check was read-only. No app is installed on the production VM, no public HTTPS staging exists, and there is no accepted fresh-host restore drill. G1–G7 have not passed; G4 and G7 remain blocked in the gate register.

## Confirmed deployment and business decisions

- New development on `dev`; reviewed promotion to `main` and a versioned release only after gates pass. VM installation uses that release, when access is supplied.
- Public HTTPS, without requiring a VPN. Five expected simultaneous users; assess correctness at ten concurrent users, including competing financial writes.
- All current local records are synthetic. Production starts with owner-approved opening stock, balances, cash custody, receivables/payables and staff setup; no demo financial history is imported.
- Recommended recovery targets adopted for planning: at most 1 minute of acknowledged-data loss (RPO) and service restored within 30 minutes (RTO). They are targets only; the recovery gate stays blocked until backup/standby design and a timed fresh-host restore prove them. Initial planning allowance: up to ₹2,000/month for off-VM backups and monitoring; confirm actual provider quotes and whether standby capacity fits this allowance before purchase.
- Public HTTPS remains the end-user path. The owner plans to buy a domain; Cloudflare DNS is the recommended initial option. Domain purchase and DNS setup are deferred until staging needs a public hostname.
- Owner sign-in will use an authenticator app and saved recovery codes. Staff will have individual accounts; the owner verifies identity and resets access. These controls must be implemented and tested before public production.
- Paper fallback adopted for the first release during internet/app outages: staff keep shift paper records, then enter/reconcile them after service returns with the outage time and owner review. The exact printed form will be decided during the pilot. Full offline app sync is deferred until conflict and duplicate-submission handling is proven.
- Backup retention is deferred until the pilot. The initial ₹2,000/month allowance remains a planning cap pending quotes; recovery-target evidence and cost fit remain required before production.
- Recipient disputes preserve the declared and actual amounts and require owner resolution. Never silently write off a difference, reduce a transfer or automatically deduct salary.
- Administrative SSH is reachable through the owner's OpenVPN network. Initial read-only VM audit: Ubuntu 24.04.5 LTS, 4 CPUs, about 8 GiB RAM and 61 GiB root disk; Docker and Compose available, clock synchronised, no running application containers. Public app HTTPS is still the intended end-user access; private administrative access does not provide public DNS/TLS automatically.
- Existing shift/closing, cash, stock and role decisions remain in `DESIGN_BRIEF.md`.

## Milestones and exit evidence

| Milestone | Scope | Current status | Exit evidence |
| --- | --- | --- | --- |
| M0 - Controlled development | `dev`, isolated synthetic lab, CI, main protection and baseline | Passed at code checkpoint `78bfa27`; later local changes require new evidence | Both-station rehearsals; 168 Django and 5 release-manifest tests; main PR/check rules and immutable version-tag rules; all hosted CI jobs passed for this checkpoint |
| M1 - Shift submission and business clock | Overnight date, 10 AM/10 PM close, grace, physical counts, reasons, submit/review/close/reopen | Partial: close workflow, snapshots, audit events and closed-date locks exist; current owner-only close edits are uncommitted and unverified | Pass boundary and late tests; enforce all agreed required records and submission rules; resolve lock behavior after submission; reject stale/concurrent approvals; retain actor/reason history; prove exceptions cannot silently bypass required records |
| M2 - Cash custody and retained change | Per-pump drawer/manager/person balances, counted cash, next-shift change, acknowledgements and disputes | Foundations implemented; integrity and full owner/recipient workflows remain incomplete | Every transfer conserves total cash; pending/disputed funds counted once; partial receipt and owner resolution tested; historical holder balances reproducible; no cross-pump leakage |
| M3 - Bank and payment reconciliation | Deposits/in-transit/confirmed bank, gross digital collections/net settlements/fees, refunds/reversals | Existing cash book, normalized payment evidence import and bank reconciliation foundations; retry, failure and end-to-end cases remain | Duplicate references and retries; provider evidence distinguished from bank evidence; failed/partial deposits; exact allocation; no cash/bank double count; reversals preserve originals |
| M4 - Operational completeness | Stock/dips/deliveries, customer credit/collections, suppliers, payroll/advances, exports, usable phone workflows | Many foundations and workflows implemented; actual station setup and owner acceptance remain incomplete | Scenario matrix passes; required vs optional features agreed; measured vs calculated stock and timestamps visible; actual opening data reviewed; closing report and exports checked |
| M5 - Production platform | Database choice, app server, environment/secrets, HTTPS/auth, off-VM recovery, logs/monitoring, deployment tooling | VM read-only preflight passed; architecture/recovery decisions unresolved | Deploy checks under actual production settings; ten-user contention/retry tests; access isolation; hardened public ingress; restore within agreed RPO/RTO; no development server or demo bootstrap |
| M6 - Staging acceptance | Exact release candidate, public-HTTPS staging, failure drills and owner/manager phone UAT | Not started | Synthetic end-to-end day plus fault cases; owner sign-off; no unresolved release blockers; staging uses production configuration and database engine with different secrets/data |
| M7 - Release and cutover | Reviewed `dev` to `main`, annotated tag, immutable image manifest, fresh verified openings, runbook and training | Not started | Release checklist accepted; tag/commit/image/schema recorded; rehearsed migration and rollback; no synthetic data or accounts; deployment from the same tested artifact |
| M8 - Controlled production pilot | One pump first, parallel paper record reconciliation, then second pump | Not started | Owner accepts matched closing reports and cash/stock/payment totals; recovery/monitoring working; rollout/rollback decision recorded |

## Gates that can stop a release

- **G0 - Source control:** main requires a PR and passing checks; released tags cannot be silently repointed. Branch protection is verified through GitHub, not assumed from this file. No direct development deployment to the current local installation.
- **G1 - Accounting correctness:** cash conservation, shift meter continuity, money precision/rounding, digital gross/fee/net allocation, custody disputes and reversal order pass independent expected-value tests. No automatic salary recovery from an unresolved shortage.
- **G2 - Integrity and concurrency:** migrations from a preserved baseline; ten-user writes with collisions and retries; exactly-once effects; no lost updates, double posting or cross-station access. SQLite compatibility is an open decision; current custom SQLite triggers must be ported/tested if the engine changes.
- **G3 - Public security:** production settings; supported WSGI/ASGI server; HTTPS, secure cookies, trusted hosts/proxies, CSRF, rate limiting, individual logins, owner MFA/recovery, holder-scoped permissions, dependency review, log redaction and secret rotation. Deliberate owner exception mechanisms cannot bypass mandatory integrity checks.
- **G4 - Recovery:** adopted planning targets of RPO ≤1 minute and RTO ≤30 minutes, separate failure-domain storage and keys, encrypted backups, measured restoration onto a fresh host, failure alerts, power-loss handling and rehearsed paper fallback. Backup frequency alone does not prove recoverability.
- **G5 - User acceptance:** owner and manager can complete both shifts on a phone; explain shortage/late submission; dispute/acknowledge cash; reconcile deposit; review dip; return/correct/approve; export a closing report. New Hindi copy must be validated if Hindi is included in release scope.
- **G6 - Release reproducibility:** exact candidate commit, complete test report, production config preflight, dependency inventory, Docker image digest, migration version, rollback plan, release notes and owner acceptance. Any candidate code or configuration change invalidates affected evidence.
- **G7 - Cutover readiness:** VM/domain/TLS/storage reviewed, restored staging rehearsal passes, approved opening values reconcile, production credentials are fresh, intended ingress is verified, and monitoring/backup alerts reach the agreed operator. The first real owner close is a post-deployment M8 acceptance step, not a prerequisite that would make release tagging circular.

All gates are required for the initial public production release. A working page, a `--deploy` check, a large number of passing tests or a version tag alone cannot pass these gates. Evidence status is tracked in `RELEASE_GATES.json`.

Software completion precedes staging, but final production readiness also depends on the actual VM, HTTPS and restore drill. VM SSH was used only for inspection on 23 October; no software installation, service changes or deployment occurred. No separate Docker API is required for this host. DNS/backup-provider API access is optional if those services are to be configured automatically later; manual setup needs the chosen domain and provider access, not API access.

## Risks the owner may not have encountered yet

- A browser timeout can mean a payment was saved but the response was lost. Safe retries need request identity and a way to check the prior result.
- Cash moves between people without creating revenue or expense. Pending acknowledgement, disputed short receipt and later bank deposit must preserve the money's history and originating pump.
- A UPI screenshot/provider success record is not the same as bank settlement. Fees, duplicates, refunds and batch settlements need separate handling.
- The calendar day and a 10 PM business-day boundary differ. Outstanding previous-day reviews must remain visible; DST/server timezone must not change Indian business dates.
- A tank difference may reflect timing, measurement or temperature. It is not automatically theft or employee liability.
- Approved corrections can affect later opening cash, meter continuity, stock and reports. Reopening one old day cannot silently restate all later approved days.
- A VM snapshot on the same disk can fail with the VM. Encryption keys and restore instructions need their own protected recovery copy.
- Source release tags and Docker tags are different. Tags can be moved; deploy the tested image by digest and record both identities.

## Technical references

- [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/): use actual production settings and a production server; keep debug disabled and production keys private.
- [Django SQLite limitations](https://docs.djangoproject.com/en/5.2/ref/databases/#sqlite-notes): database behavior and concurrent locking need measured validation; changing engines is not a configuration-only promise here.
- [Docker image digests](https://docs.docker.com/dhi/explore/security-concepts/digests/): record immutable image content identity in the release manifest.
