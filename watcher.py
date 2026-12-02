#!/usr/bin/env python3
"""
AIS2 exam-term swapper.

Keeps ONE logged-in session open and polls the exam list.
When "Histologia a embryologia 2" gets a free seat at 08:00 on December 21 or 22, 2026:
  1. sign out of the Histologia term held at that moment
  2. sign in to the free December term
  3. e-mail the result, then exit (= stop watching)
If signing in fails after the sign-out, it restores the old registration
before resuming the watch.
Only subject L-S-VL-019 is ever touched. `--test` checks sign-in/out safely.
"""
import os
import smtplib
import sys
import time
from datetime import datetime, timedelta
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
WANTED_DATES = ("2026-12-21", "2026-12-22")  # in order of preference
WANTED_TIME = "08:00"

FIRST_MINUTE_INTERVAL_SECONDS = 1
POLL_INTERVAL_SECONDS = 2.5
BRATISLAVA = ZoneInfo("Europe/Bratislava")
WATCH_START = datetime(2026, 12, 4, 21, tzinfo=BRATISLAVA)
FIRST_MINUTE_END = WATCH_START + timedelta(minutes=1)
WATCH_END = WATCH_START + timedelta(minutes=15)
AUTH_RETRY_DELAY_SECONDS = 60 * 60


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
    log(f"E-mail sent to {', '.join(NOTIFY_TO)}")


class UnauthorizedError(RuntimeError):
    pass


class WatchWindowEnded(Exception):
    pass


class Session:
    """One browser + one logged-in AIS session, kept alive for the whole run."""

    def __init__(self, playwright, deadline):
        self.browser = playwright.chromium.launch()
        self.context = self.browser.new_context()
        self.api = self.context.request  # shares cookies with the browser context
        self.token = None
        self.deadline = deadline

    def login(self):
        while True:
            try:
                self._login()
                return
            except UnauthorizedError as error:
                self._wait_after_unauthorized(error)

    def _wait_after_unauthorized(self, error):
        self.token = None
        log(f"{error}; waiting 1 hour before the next AIS2 login attempt.")
        remaining = self.deadline - time.monotonic() if self.deadline is not None else float("inf")
        time.sleep(max(0, min(AUTH_RETRY_DELAY_SECONDS, remaining)))
        if remaining <= AUTH_RETRY_DELAY_SECONDS:
            raise WatchWindowEnded

    def _login(self):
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
        request = getattr(self.api, method)
        r = request(url, headers=self._hdr(), **kw)
        if r.status == 401:
            try:
                self.refresh_token()
            except UnauthorizedError as error:
                self._wait_after_unauthorized(error)
                self.login()
            except Exception:
                self.login()
            r = request(url, headers=self._hdr(), **kw)
        while r.status == 401:
            self._wait_after_unauthorized("AIS2 request still returned HTTP 401 after token renewal")
            self.login()
            r = request(url, headers=self._hdr(), **kw)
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


def wanted_terms(terms):
    targets = [
        term
        for term in subject_terms(terms)
        if term["datumEn"] in WANTED_DATES
        and ":".join((term["cas"] or "").strip().split(":")[:2]).zfill(5) == WANTED_TIME
    ]
    return sorted(targets, key=lambda term: WANTED_DATES.index(term["datumEn"]))


def free_wanted(terms):
    for t in wanted_terms(terms):
        if not t["terminNaplneny"] and t["mozeSaPrihlasit"] and not t["datumPrihlasenia"]:
            yield t


def reserve(s, target, old):
    if not WATCH_START <= datetime.now(BRATISLAVA) < WATCH_END:
        return "closed"
    log(f"FREE SEAT: {describe(target)}")
    if DRY_RUN:
        return "dry"

    if old is not None:
        try:
            ok, error = s.sign_out(old)
        except (PlaywrightError, RuntimeError, WatchWindowEnded) as exc:
            log(f"Could not confirm sign-out of {describe(old)}: {exc}")
            return "uncertain"
        if not ok:
            log(f"Sign-out of {describe(old)} failed: {error}")
            return "retry"

    try:
        ok, error = s.sign_in(target)
    except (PlaywrightError, RuntimeError, WatchWindowEnded) as exc:
        # A failed response may still have changed the registration.
        ok, error = True, str(exc)
    if ok:
        try:
            registered = any(
                t["id"] == target["id"] and t["datumPrihlasenia"]
                for t in subject_terms(s.list_terms())
            )
        except (PlaywrightError, RuntimeError, WatchWindowEnded) as exc:
            log(f"Could not verify sign-in to {describe(target)}: {exc}")
            return "uncertain"
        if registered:
            return "reserved"

    log(f"Sign-in to {describe(target)} failed: {error or 'registration was not confirmed'}")
    if old is not None:
        try:
            ok, error = s.sign_in(old)
        except (PlaywrightError, RuntimeError, WatchWindowEnded) as exc:
            ok, error = False, str(exc)
        if not ok:
            log(f"Could not restore {describe(old)}: {error}")
            return "uncertain"
        log(f"Restored {describe(old)}")
    return "retry"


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


def watch(session, deadline):
    while time.monotonic() < deadline:
        try:
            session.login()
            break
        except (PlaywrightError, RuntimeError) as error:
            log(f"Login failed: {error}")
            time.sleep(max(0, min(5, deadline - time.monotonic())))
    else:
        return None

    wait = (WATCH_START - datetime.now(BRATISLAVA)).total_seconds()
    if wait > 0:
        log(f"Session open. Waiting for the first poll at {WATCH_START:%H:%M %Z}.")
        time.sleep(wait)

    polls = 0
    last_attempt = None
    first_minute_deadline = deadline - (WATCH_END - FIRST_MINUTE_END).total_seconds()
    while time.monotonic() < deadline:
        poll_started = time.monotonic()
        try:
            terms = session.list_terms()
        except (PlaywrightError, RuntimeError) as error:
            log(f"Poll failed: {error}")
        else:
            targets = wanted_terms(terms)
            registered = next((t for t in targets if t["datumPrihlasenia"]), None)
            if registered is not None:
                return "reserved", describe(registered)

            candidates = list(free_wanted(terms))
            summary = ", ".join(
                f"{describe(t)}={'FULL' if t['terminNaplneny'] else 'FREE' if t['mozeSaPrihlasit'] else 'CLOSED'}"
                for t in targets
            )
            polls += 1
            log(f"Poll #{polls}: {summary or 'no target terms listed'}")
            if candidates:
                target = next((t for t in candidates if t["id"] != last_attempt), candidates[0])
                old = next((t for t in subject_terms(terms) if t["datumPrihlasenia"]), None)
                result = reserve(session, target, old)
                if result in ("reserved", "uncertain"):
                    return result, describe(target)
                if result == "retry":
                    last_attempt = target["id"]

        interval = FIRST_MINUTE_INTERVAL_SECONDS if poll_started < first_minute_deadline else POLL_INTERVAL_SECONDS
        next_poll = min(poll_started + interval, deadline)
        time.sleep(max(0, next_poll - time.monotonic()))
    return None


def main():
    test_mode = "--test" in sys.argv
    now = datetime.now(BRATISLAVA)
    if not test_mode and now.date() != WATCH_START.date():
        log(f"Watch is scheduled for {WATCH_START:%Y-%m-%d %H:%M %Z}.")
        return 0

    result = None
    detail = ""
    if test_mode or now < WATCH_END:
        deadline = None if test_mode else time.monotonic() + (WATCH_END - now).total_seconds()
        try:
            with sync_playwright() as p:
                session = Session(p, deadline)
                try:
                    if test_mode:
                        session.login()
                        return run_test(session)
                    outcome = watch(session, deadline)
                    if outcome:
                        result, detail = outcome
                finally:
                    session.close()
        except WatchWindowEnded:
            log("AIS2 authorization cooldown reached the end of the watch.")
        except (PlaywrightError, RuntimeError) as error:
            if test_mode:
                raise
            log(f"Watcher error: {error}")
            if result is None:
                detail = f" Watcher error: {error}"

    if result is None:
        remaining = (WATCH_END - datetime.now(BRATISLAVA)).total_seconds()
        if remaining > 0:
            time.sleep(remaining)
    Path("done.flag").write_text(result or "expired")
    if result == "reserved":
        log(f"Confirmed registration for {detail}.")
        if not DRY_RUN:
            send_email("AIS2: exam term reserved", f"Confirmed Histológia a embryológia 2 registration for {detail}.")
    elif result == "uncertain":
        log(f"Could not confirm the registration after attempting {detail}.")
        send_email(
            "AIS2: registration needs verification",
            f"Could not confirm the registration after attempting {detail}. Check your current registration in AIS2.",
        )
    else:
        log("No target registration was confirmed.")
        if not DRY_RUN:
            send_email(
                "AIS2: no exam term reserved",
                "The December 4 watch ended without a confirmed reservation for December 21 or 22 at 08:00."
                + detail,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
