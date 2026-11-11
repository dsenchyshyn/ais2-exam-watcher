# ais2-exam-watcher

Watches AIS2 exam terms for **Histológia a embryológia 2**. When 17.12.2026 or
18.12.2026 gets a free seat it signs out of 10.02.2027, signs in to the free
December date, e-mails the result and stops.

One login, one kept-open session, a poll every 10-15 s (no GitHub Actions - that
would log in again on every check). Runs on your Mac.

    cp .env.example .env   # fill in AIS_USERNAME / AIS_PASSWORD / GMAIL_APP_PASSWORD
    ./run.sh               # DRY_RUN=1 by default: only logs, changes nothing
    # when happy: set DRY_RUN=0 in .env

Stop it any time with Ctrl+C. The Mac must stay awake (run.sh uses `caffeinate`).
