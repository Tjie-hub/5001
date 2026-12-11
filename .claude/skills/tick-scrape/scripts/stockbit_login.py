"""Stockbit: reuse saved session; else autofill keyring creds (you only approve OTP on phone); report result."""
import sys, time, json
from browser_session import get_stealth_page
from stockbit_creds import get as get_creds

TIMEOUT = 600
def logged_in(page):
    try:
        return page.evaluate("""() => ['eipoToken','eipoRefreshToken','sb_auth_flags']
            .filter(k => localStorage.getItem(k)).length >= 2""")
    except Exception:
        return False

def autofill(page, user, pw):
    try:
        pwd = page.locator("input[type=password]:visible").first
        pwd.wait_for(timeout=15000)
        usr = page.locator("input:visible:not([type=password]):not([type=hidden]):not([type=checkbox])").first
        usr.fill(user); pwd.fill(pw)
        pwd.press("Enter")
        return True
    except Exception as e:
        print(f"AUTOFILL_SKIPPED ({type(e).__name__}); fill manually", flush=True)
        return False

with get_stealth_page() as page:
    page.goto("https://stockbit.com/", wait_until="domcontentloaded"); time.sleep(5)
    if logged_in(page):
        print("ALREADY_LOGGED_IN (saved session reused)", flush=True)
    else:
        page.goto("https://stockbit.com/login", wait_until="domcontentloaded")
        creds = get_creds()
        if creds and autofill(page, *creds):
            print("WAITING_FOR_OTP: approve on your phone", flush=True)
        else:
            print("WAITING_FOR_LOGIN: fill username/password, approve OTP on phone", flush=True)
        end = time.time() + TIMEOUT
        while time.time() < end and not logged_in(page): time.sleep(2)
        if not logged_in(page):
            print("FAILED: login not detected within timeout", flush=True); sys.exit(1)
        print("LOGIN_SUCCESS", flush=True)
    time.sleep(4)
    print("SCRAPE:", json.dumps({"url": page.url, "title": page.title(),
          "text": page.inner_text("body")[:600]}, ensure_ascii=False), flush=True)
