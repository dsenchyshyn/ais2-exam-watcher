#!/usr/bin/env python3
"""
AIS2 exam-term swapper.

Keeps ONE logged-in session open and checks the exam list every 5 minutes.
Goal: be registered for "Histologia a embryologia 2" on December 15-18, 21 or 22, 2026
(any time). Being registered on any of those days is success: e-mail, then stop.
Otherwise, when one of them has a free seat (the earliest one wins):
  1. sign out of the Histologia term held at that moment
  2. sign in to the free target term and verify it
  3. e-mail the result
If signing in fails after the sign-out, it restores the old registration
and keeps watching.
Only subject L-S-VL-019 is ever touched. `--test` checks sign-in/out safely.
"""
import os
import smtplib
import sys
import time
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import Error as PlaywrightError, sync_playwright

def load_env():
    f = Path(__file__).parent / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()

BASE = "https://ais2.uniba.sk"
ZL = int(os.environ["AIS_ZL"])  # your "zapisny list" id (from the AIS exam-page URL ?zl=...)
LIST_URL = f"{BASE}/ais/rest/portal/student-predmety/skusky/{ZL}/v2?lng=SK"
TOKEN_URL = f"{BASE}/ais/rest/apps/get-access-token"
TERMIN_URL = f"{BASE}/ais/rest/portal/student-predmety/termin/{{id}}/student/{{zl}}"
LOGIN_URL = f"{BASE}/ais/login.do"
# Header the AIS web app itself sends to obtain a token.
TOKEN_REQ_HEADER = {"1lWgbIBjRKNgrgH": "2llVM1Fl3M"}

SUBJECT_CODE = "L-S-VL-019"            # Histologia a embryologia 2
WANTED_DATES = ("2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18",
                "2026-12-21", "2026-12-22")

POLL_INTERVAL_SECONDS = 5 * 60
BRATISLAVA = ZoneInfo("Europe/Bratislava")
# AIS2 closes registration for the last target days (21 and 22) at this moment.
WATCH_END = datetime(2026, 12, 18, 8, tzinfo=BRATISLAVA)
RETRY_FAILED_TERM_SECONDS = 30 * 60
MAX_QUICK_AUTH_FAILURES = 3
AUTH_COOLDOWN_SECONDS = 60 * 60


USERNAME = os.environ["AIS_USERNAME"]
PASSWORD = os.environ["AIS_PASSWORD"]
GMAIL_USER = os.environ.get("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
NOTIFY_TO = [a.strip() for a in os.environ.get("NOTIFY_TO", "").split(",") if a.strip()]
DRY_RUN = os.environ.get("DRY_RUN", "1") == "1"
ZVEREJNIT = os.environ.get("ZVEREJNIT", "false").lower()


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def send_email(subject, body):
    if not (GMAIL_USER and GMAIL_APP_PASSWORD and NOTIFY_TO):
        raise RuntimeError("E-mail not sent: GMAIL_USER, GMAIL_APP_PASSWORD and NOTIFY_TO are required")
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = GMAIL_USER
    msg["To"] = ", ".join(NOTIFY_TO)
    for attempt in range(1, 4):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
                smtp.login(GMAIL_USER, GMAIL_APP_PASSWORD)
                smtp.sendmail(GMAIL_USER, NOTIFY_TO, msg.as_string())
        except OSError as error:
            if attempt == 3:
                raise
            log(f"E-mail attempt {attempt} failed: {error}; retrying.")
            time.sleep(5)
        else:
            break
    log(f"E-mail sent to {len(NOTIFY_TO)} recipient(s)")  # Actions logs are public


class UnauthorizedError(RuntimeError):
    pass


class Session:
    """One browser + one logged-in AIS session, kept alive for the whole run."""

    def __init__(self, playwright):
        self.browser = playwright.chromium.launch()
        self.context = None
        self.api = None
        self.token = None

    def login(self):
        """Log in from a clean browser context, dropping any stale cookies."""
        self.token = None
        if self.context is not None:
            self.context.close()
        self.context = self.browser.new_context()
        self.api = self.context.request  # shares cookies with the browser context
        log("Logging in to AIS2 ...")
        page = self.context.new_page()
        try:
            response = page.goto(LOGIN_URL)
            if response is not None and response.status == 401:
                raise UnauthorizedError("AIS2 login page returned HTTP 401")
            page.wait_for_load_state("networkidle")
            if "idp.uniba.sk" in page.url:
                page.get_by_placeholder("Username").fill(USERNAME)
                page.get_by_placeholder("Password").fill(PASSWORD)
                page.get_by_role("button", name="Login").click()
                page.wait_for_load_state("networkidle")
            btn = page.get_by_role("button", name="Prihlásiť")
            if btn.count():
                btn.first.click()
                page.wait_for_load_state("networkidle")
        finally:
            page.close()
        self.refresh_token()
        log("Logged in, session open.")

    def refresh_token(self):
        r = self.api.post(TOKEN_URL, headers=TOKEN_REQ_HEADER)
        if r.status == 401:
            raise UnauthorizedError("AIS2 access token request returned HTTP 401")
        tok = r.headers.get("aisauth")
        if not tok:
            raise RuntimeError(f"No access token (status {r.status})")
        self.token = tok

    def _hdr(self):
        return {"AISAuth": self.token}

    def _call(self, method, url, **kw):
        if self.token is None:
            self.login()
        request = getattr(self.api, method)
        r = request(url, headers=self._hdr(), **kw)
        if r.status == 401:
            try:
                self.refresh_token()
            except RuntimeError:
                self.login()
            request = getattr(self.api, method)
            r = request(url, headers=self._hdr(), **kw)
            if r.status == 401:
                self.token = None
                raise UnauthorizedError("AIS2 returned HTTP 401 after renewing the session")
        new = r.headers.get("aisauth")
        if new:
            self.token = new
        return r

    def list_terms(self):
        r = self._call("get", LIST_URL)
        if r.status != 200:
            raise RuntimeError(f"list failed: HTTP {r.status}")
        return r.json()

    def sign_out(self, term):
        _guard(term)
        r = self._call("delete", TERMIN_URL.format(id=term["id"], zl=term["idPredmetZl"]))
        return r.status == 200, _err(r)

    def sign_in(self, term):
        _guard(term)
        r = self._call(
            "post",
            TERMIN_URL.format(id=term["id"], zl=term["idPredmetZl"]),
            params={"zverejnit": ZVEREJNIT},
        )
        return r.status == 200, _err(r)

    def close(self):
        self.browser.close()


ALLOWED_SUBJECTS = {SUBJECT_CODE}  # run_test may add one extra subject for a safe test


def _guard(term):
    if term["predmetSkratka"] not in ALLOWED_SUBJECTS:
        raise RuntimeError(f"Refusing to touch other subject: {term['predmetSkratka']}")


def _err(r):
    if r.status == 200:
        return ""
    try:
        return r.json().get("message") or r.text()
    except Exception:
        return f"HTTP {r.status}"


def subject_terms(terms):
    return [t for t in terms if t["predmetSkratka"] == SUBJECT_CODE]


def describe(t):
    return f'{t["datumSk"]} {t["cas"]}'


def starts_at(t):
    return t["datumEn"], (t["cas"] or "").zfill(5)


def wanted_terms(terms):
    """Target-day terms, earliest first."""
    return sorted((t for t in subject_terms(terms) if t["datumEn"] in WANTED_DATES), key=starts_at)


def registration_open(t, now):
    closes = t.get("datumPrihlasDoSk")  # e.g. "18.12.2026, 08.00"
    if not closes:
        return True
    return now < datetime.strptime(closes, "%d.%m.%Y, %H.%M").replace(tzinfo=BRATISLAVA)


def free_wanted(terms, now):
    return [
        t for t in wanted_terms(terms)
        if not t["terminNaplneny"] and t["mozeSaPrihlasit"] and not t["datumPrihlasenia"]
        and registration_open(t, now)
    ]


def is_registered(s, term):
    return any(t["id"] == term["id"] and t["datumPrihlasenia"] for t in subject_terms(s.list_terms()))


def reserve(s, target, old):
    """Move the registration to target. Returns (status, human-readable detail)."""
    log(f"FREE SEAT: {describe(target)}")
    if DRY_RUN:
        return "dry", "dry run, nothing changed"
    errors = (PlaywrightError, RuntimeError)

    if old is not None:
        try:
            ok, error = s.sign_out(old)
        except errors as exc:
            return "uncertain", f"Could not confirm sign-out of {describe(old)}: {exc}"
        if not ok:
            return "failed", f"Sign-out of {describe(old)} was rejected ({error}). Nothing changed."

    try:
        ok, error = s.sign_in(target)
    except errors as exc:
        ok, error = False, str(exc)
    # A lost response may still have changed the registration, so always check.
    try:
        if is_registered(s, target):
            return "reserved", describe(target)
    except errors as exc:
        return "uncertain", f"Could not verify sign-in to {describe(target)}: {exc}"

    failure = f"Sign-in to {describe(target)} failed ({error or 'registration was not confirmed'})."
    if old is None:
        return "failed", failure
    try:
        ok, error = s.sign_in(old)
        if is_registered(s, old):
            return "failed", f"{failure} The old term {describe(old)} was restored."
    except errors as exc:
        error = str(exc)
    return "uncertain", f"{failure} COULD NOT RESTORE the old term {describe(old)} ({error})."


def run_test(s, code="L-S-VL-014"):
    """Sign in + out on a FREE term of a test subject (default Fyziologia 2)."""
    ALLOWED_SUBJECTS.add(code)
    terms = s.list_terms()
    sub = [t for t in terms if t["predmetSkratka"] == code]
    mine = [t for t in sub if t["datumPrihlasenia"]]
    log(f"Currently registered ({code}): " + ", ".join(describe(t) for t in mine))
    cand = [t for t in sub if not t["terminNaplneny"] and t["mozeSaPrihlasit"] and not t["datumPrihlasenia"]]
    if not cand:
        log(f"TEST: no free {code} term to test with.")
        return 1
    t = cand[0]
    log(f"TEST: sign IN to free term {describe(t)}")
    ok, err = s.sign_in(t)
    log(f"TEST: sign-in -> {'OK' if ok else 'REJECTED: ' + err}")
    if ok:
        for _ in range(5):
            ok_out, err_out = s.sign_out(t)
            if ok_out:
                break
            time.sleep(1)
        log(f"TEST: sign OUT -> {'OK' if ok_out else 'FAILED: ' + err_out + '  (CHECK AIS2!)'}")
    now = s.list_terms()
    after = [describe(x) for x in now if x["predmetSkratka"] == code and x["datumPrihlasenia"]]
    log(f"After test, registered ({code}): " + (", ".join(after) or "none"))
    hist = [describe(x) for x in subject_terms(now) if x["datumPrihlasenia"]]
    log("Histologia (must be unchanged): " + ", ".join(hist))
    return 0 if sorted(after) == sorted(describe(x) for x in mine) else 2


def notify(subject, body):
    """E-mail that must not interrupt the watch if sending fails."""
    try:
        send_email(subject, body)
    except (OSError, RuntimeError) as error:
        log(f"Could not send e-mail: {error}")


def check(session, blocked):
    """One poll. Returns ("done", detail) once registered on a target day, else None."""
    terms = session.list_terms()
    held = next((t for t in subject_terms(terms) if t["datumPrihlasenia"]), None)
    targets = wanted_terms(terms)
    summary = ", ".join(f"{describe(t)}={'FULL' if t['terminNaplneny'] else 'FREE'}" for t in targets)
    log(f"Registered: {describe(held) if held else 'none'} | {summary or 'no target terms listed'}")
    if held is not None and held["datumEn"] in WANTED_DATES:
        return "done", describe(held)

    now = datetime.now(BRATISLAVA)
    target = next((t for t in free_wanted(terms, now) if blocked.get(t["id"], 0) <= time.monotonic()), None)
    if target is None:
        return None
    status, detail = reserve(session, target, held)
    log(f"Result: {status}: {detail}")
    if status == "reserved":
        return "done", detail
    if status != "dry":
        blocked[target["id"]] = time.monotonic() + RETRY_FAILED_TERM_SECONDS
        subject = "AIS2: CHECK your registration" if status == "uncertain" else "AIS2: swap failed"
        notify(subject, f"{detail}\nThe watcher keeps running. Check your registration in AIS2.")
    return None


def watch(session, deadline):
    """Poll until success, WATCH_END or the end of this run (deadline)."""
    blocked = {}
    failures = auth_failures = 0
    while time.monotonic() < deadline and datetime.now(BRATISLAVA) < WATCH_END:
        started = time.monotonic()
        delay = POLL_INTERVAL_SECONDS
        try:
            outcome = check(session, blocked)
        except UnauthorizedError as error:
            session.token = None  # next poll logs in from scratch
            auth_failures += 1
            log(f"Authorization failed ({auth_failures}): {error}")
            if auth_failures >= MAX_QUICK_AUTH_FAILURES:
                delay = AUTH_COOLDOWN_SECONDS
        except (PlaywrightError, RuntimeError) as error:
            failures += 1
            log(f"Poll failed ({failures}): {error}")
            if failures >= 3:
                session.token = None
        else:
            failures = auth_failures = 0
            if outcome:
                return outcome
        time.sleep(max(0, min(started + delay, deadline) - time.monotonic()))
    return None


def main():
    test_mode = "--test" in sys.argv
    runtime = float(os.environ.get("MAX_RUNTIME_MIN", "0"))
    deadline = time.monotonic() + runtime * 60 if runtime else float("inf")

    outcome = None
    if test_mode or datetime.now(BRATISLAVA) < WATCH_END:
        with sync_playwright() as p:
            session = Session(p)
            try:
                if test_mode:
                    session.login()
                    return run_test(session)
                outcome = watch(session, deadline)
            finally:
                session.close()

    # done.flag is written only after the final e-mail, so a failed e-mail is retried by the next run.
    if outcome:
        send_email(
            "AIS2: exam term reserved",
            f"You are registered for Histológia a embryológia 2 on {outcome[1]}. The watcher has stopped.",
        )
        Path("done.flag").write_text("reserved")
    elif datetime.now(BRATISLAVA) >= WATCH_END:
        send_email(
            "AIS2: watch ended without a term",
            "Registration for December 15-18 and 21-22 is over and no target term was reserved. "
            "Check your current registration in AIS2.",
        )
        Path("done.flag").write_text("expired")
    return 0


if __name__ == "__main__":
    sys.exit(main())
