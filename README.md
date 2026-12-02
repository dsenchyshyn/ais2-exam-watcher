# ais2-exam-watcher

Watches AIS2 exam terms for **Histológia a embryológia 2** at 08:00 on December
21 and 22, 2026. It prefers December 21 if both terms are available.
The watcher moves the existing registration to the selected term,
verifies the new registration, e-mails the result and stops.

## GitHub Actions

The watcher polls every 2.5 seconds on December 4, 2026 from 21:00 to 21:15
Bratislava time and every 5 minutes outside that window. Each run normally
lasts up to 4 hours 35 minutes. A run due to end within five minutes before or
during the fast polling window keeps its session until the end of the window.
The watcher attempts a move only while registration is open, from December 4
at 21:00 to December 18 at 08:00 Bratislava time.
If AIS2 returns HTTP 401 while issuing a token or after a token refresh, the
watcher waits one hour before logging in again. A run that reaches its time
limit during the pause waits out the full hour before handing off to the next
run. The 15-minute cron schedule provides a fallback, and concurrency allows
one active run at a time.

Set the repository Actions variable `DRY_RUN=0` to enable registration changes
and e-mail notifications. After confirming a new registration, the watcher
tries to send the e-mail up to three times. The workflow disables itself and
already queued runs skip watching.

## Local run

Run `cp .env.example .env`, fill in your AIS2 and Gmail settings, then run
`./run.sh`. Set `DRY_RUN=0` in `.env` to enable registration changes. The
default dry run only logs availability.

Stop it any time with Ctrl+C. The Mac must stay awake (run.sh uses `caffeinate`).
