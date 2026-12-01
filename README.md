# ais2-exam-watcher

Watches AIS2 exam terms for **Histológia a embryológia 2** on December 15–18,
2026. If multiple dates are available, the order of preference is 17, 18, 15,
then 16. The watcher moves the existing registration to the selected date,
verifies the new registration, e-mails the result and stops.

## GitHub Actions

Each run polls AIS2 every 5 minutes for up to 4 hours 45 minutes. If AIS2 returns
HTTP 401 while issuing a token or after the token has been refreshed, the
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
