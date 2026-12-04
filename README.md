# ais2-exam-watcher

Watches AIS2 exam terms for **Histológia a embryológia 2**. The goal is a
registration on December 15–18, 21 or 22, 2026, at any time of day. The earliest
free term wins. Once registered on any of those days, it e-mails and stops.

Every 5 minutes it reads the current registration and the free seats. Before
signing out of the held term it checks that the new one has a seat and that its
registration is still open. If signing in fails, it restores the old term,
e-mails and keeps watching (the failed term is skipped for 30 minutes).

## GitHub Actions

One logged-in session is kept for each run of about 5 h 40 min, then the next run
is started. A 15-minute cron is the fallback. After HTTP 401 it logs in again on
the next check; after 3 failures in a row it waits an hour. The workflow disables
itself on success, or on December 18 at 08:00 when registration closes.

Set the repository Actions variable `DRY_RUN=0` to enable registration changes.

## Local run

Run `cp .env.example .env`, fill in your AIS2 and Gmail settings, then run
`./run.sh`. Set `DRY_RUN=0` in `.env` to enable registration changes. The
default dry run only logs availability.

Stop it any time with Ctrl+C. The Mac must stay awake (run.sh uses `caffeinate`).
