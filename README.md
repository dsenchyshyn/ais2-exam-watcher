# ais2-exam-watcher

Watches AIS2 exam terms for **Histológia a embryológia 2** at 08:00 on December
21 and 22, 2026. It prefers December 21 if both terms are available.
The watcher moves the existing registration to the selected term,
verifies the new registration, e-mails the result and stops.

## GitHub Actions

On December 4, 2026, GitHub Actions starts at 20:15 Bratislava time, with
fallback triggers at 20:30 and 20:45. The watcher logs in before the first
poll and waits with its session open. It polls every second from 21:00 to
21:01, then every 2.5 seconds until 21:15 Bratislava time. It stops early if
it confirms a reservation.

Set the repository Actions variable `DRY_RUN=0` to enable registration changes
and e-mail notifications. If the watcher reaches 21:15 without a confirmed
reservation, it sends a failure e-mail. The workflow disables itself after
the result and queued fallback runs skip watching.

## Local run

Run `cp .env.example .env`, fill in your AIS2 and Gmail settings, then run
`./run.sh`. Set `DRY_RUN=0` in `.env` to enable registration changes. The
default dry run only logs availability.

Stop it any time with Ctrl+C. The Mac must stay awake (run.sh uses `caffeinate`).
