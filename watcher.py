#!/usr/bin/env python3
"""
AIS2 exam-term swapper.

Keeps ONE logged-in session open and polls the exam list every 10-15 s.
When "Histologia a embryologia 2" gets a free seat on 15–18 December 2026:
  1. sign out of the Histologia term held at that moment
  2. sign in to the free December term
  3. e-mail the result, then exit (= stop watching)
If signing in fails after the sign-out, it signs in to the old term again
(no tries on other dates) and e-mails what happened.
Only subject L-S-VL-019 is ever touched. `--test` checks sign-in/out safely.
"""
import os
import random
import smtplib
import sys
import time
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path

from playwright.sync_api import sync_playwright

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
WANTED_DATES = ["2026-12-17", "2026-12-18", "2026-12-15", "2026-12-16"]  # in order of preference

POLL_MIN, POLL_MAX = 10, 15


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


class Session:
    """One browser + one logged-in AIS session, kept alive for the whole run."""

    def __init__(self, playwright):
        self.browser = playwright.chromium.launch()
        self.context = self.browser.new_context()
        self.api = self.context.request  # shares cookies with the browser context
        self.token = None

    def login(self):
        log("Logging in to AIS2 ...")
        page = self.context.new_page()
        page.goto(LOGIN_URL)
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
        page.close()
        self.refresh_token()
        log("Logged in, session open.")

    def refresh_token(self):
        r = self.api.post(TOKEN_URL, headers=TOKEN_REQ_HEADER)
        tok = r.headers.get("aisauth")
        if not tok:
            raise RuntimeError(f"No access token (status {r.status})")
        self.token = tok

    def _hdr(self):
        return {"AISAuth": self.token}

    def _call(self, method, url, **kw):
        r = getattr(self.api, method)(url, headers=self._hdr(), **kw)
        if r.status == 401:  # token expired -> new token, else full re-login
            try:
                self.refresh_token()
            except Exception:
                self.login()
            r = getattr(self.api, method)(url, headers=self._hdr(), **kw)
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


def registered(terms, date_en):
    return any(t["datumEn"] == date_en and t["datumPrihlasenia"] for t in subject_terms(terms))


def free_wanted(terms):
    by_date = {t["datumEn"]: t for t in subject_terms(terms)}
    for d in WANTED_DATES:
        t = by_date.get(d)
        if t and not t["terminNaplneny"] and t["mozeSaPrihlasit"] and not t["datumPrihlasenia"]:
            yield t


def swap(s, terms):
    sub = subject_terms(terms)
    old = next((t for t in sub if t["datumPrihlasenia"]), None)  # the term held right now
    candidates = list(free_wanted(terms))
    if not old:
        log("Not registered on any Histologia term - nothing to give up, stopping.")
        return "no-old"
    if not candidates:
        return "no-candidate"

    first = candidates[0]
    log(f"FREE SEAT: {describe(first)}  -> swapping {describe(old)} -> {describe(first)}")
    if DRY_RUN:
        log("DRY_RUN=1: not changing anything.")
        return "dry"

    ok, err = s.sign_out(old)
    if not ok:
        log(f"Sign-out of old term failed ({err}); nothing changed.")
        return "out-failed"
    log(f"Signed out of {describe(old)}")

    ok, err = s.sign_in(first)
    if ok and registered(s.list_terms(), first["datumEn"]):
        Path("done.flag").write_text("done")
        body = (
            "Rezervacia hotova / reservation done.\n\n"
            f"Histologia a embryologia 2: signed OUT of {describe(old)}, "
            f"signed IN to {describe(first)}.\n\nAIS2: {BASE}/ais/apps/student-predmety/sk/skusky?zl={ZL}"
        )
        send_email("AIS2: reserved Histologia a embryologia 2 on " + first["datumSk"], body)
        return "done"

    log(f"Sign-in to {describe(first)} failed ({err}); signing in to the old term again.")
    ok2, err2 = s.sign_in(old)
    state = (
        f"signed in to the old term {describe(old)} again"
        if ok2
        else f"COULD NOT sign in to the old term again ({err2}) - CHECK AIS2 NOW"
    )
    Path("done.flag").write_text("failed")
    send_email(
        "AIS2: swap FAILED for Histologia a embryologia 2",
        f"Signed out of {describe(old)}, sign-in to {describe(first)} failed ({err}); {state}.",
    )
    return "failed"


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


def main():
    with sync_playwright() as p:
        s = Session(p)
        try:
            s.login()
            if "--test" in sys.argv:
                return run_test(s)
            runtime = os.environ.get("MAX_RUNTIME_MIN")
            deadline = time.monotonic() + float(runtime) * 60 if runtime else None
            polls = 0
            last_state = None
            while deadline is None or time.monotonic() < deadline:
                poll_started = time.monotonic()
                try:
                    terms = s.list_terms()
                except Exception as e:  # network blip / session lost -> re-login
                    log(f"Poll error: {e}; re-logging in")
                    time.sleep(5)
                    try:
                        s.login()
                    except Exception as e2:
                        log(f"Re-login failed: {e2}")
                    continue

                if polls == 0 and any(registered(terms, d) for d in WANTED_DATES):
                    log("Already registered on a target date - done.")
                    Path("done.flag").write_text("done")
                    return 0
                state = tuple(
                    (t["datumEn"], t["terminNaplneny"]) for t in subject_terms(terms) if t["datumEn"] in WANTED_DATES
                )
                polls += 1
                summary = ", ".join(f"{d}={'FULL' if full else 'FREE'}" for d, full in state)
                changed = "  (CHANGED)" if last_state is not None and state != last_state else ""
                log(f"poll #{polls}: {summary or 'no target dates listed'}{changed}")
                last_state = state

                if list(free_wanted(terms)):
                    result = swap(s, terms)
                    if result == "no-old":
                        Path("done.flag").write_text(result)
                    if result in ("done", "failed", "no-old"):
                        log(f"Finished: {result}. Stopping watcher.")
                        return 0

                next_poll = poll_started + random.uniform(POLL_MIN, POLL_MAX)
                if deadline is not None:
                    next_poll = min(next_poll, deadline)
                time.sleep(max(0, next_poll - time.monotonic()))
            log("Max runtime reached; ending this session.")
            return 0
        finally:
            s.close()


if __name__ == "__main__":
    sys.exit(main())
