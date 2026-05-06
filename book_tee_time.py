#!/usr/bin/env python3
"""
EZLinks Golf — Weekly Tee Time Scheduler
========================================
River Ridge Golf Club (NC)

Production:
  - Friday 7 PM ET   -> hunt Saturday 2 weeks out
  - Saturday 7 PM ET -> hunt Sunday 2 weeks out
  - Default slot window: 7:00 AM–9:30 AM
  - Prep starts 8 minutes before booking window
  - During prep: Chrome guardian opens Chrome and this script date-flip refreshes
  - Attempts: 5 tries, 30 sec apart, then wait 60 minutes
  - Retries until each hunt's own deadline

Manual CLI:
  Preferred:
    python3 book_tee_time.py --booking-date 2026-05-16 --tee-window 15:00-15:30 --run-at 09:59 --isolated --prep

  Other:
    --dry-run     implies isolated and stops before booking
    --prep        no value = default 8 minutes
    --prep 5      custom prep minutes
    --isolated    uses port 9223 and ChromeProfile_Isolated, no state changes; REAL booking unless --dry-run is used

Requirements:
  pip install playwright pytz requests
  playwright install chromium
"""

import argparse
import asyncio
import logging
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytz
from playwright.async_api import async_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
STATE_FILE = SCRIPT_DIR / "golf_state.env"
LOG_FILE = SCRIPT_DIR / "golf_scheduler.log"
MANUAL_HOLD_FILE = SCRIPT_DIR / "manual_chrome_hold.flag"
ENV_FILE = SCRIPT_DIR / ".env"
STORAGE_STATE_FILE = SCRIPT_DIR / "golf_storage_state.json"

LOGIN_URL = "https://rridgencmem.ezlinksgolf.com/index.html#!/login"
SEARCH_URL = "https://rridgencmem.ezlinksgolf.com/index_modern.html#!/search"
NUM_PLAYERS = 2

NORMAL_EARLIEST = (7, 0)
NORMAL_LATEST = (9, 30)
BACKFILL_EARLIEST = (15, 0)
BACKFILL_LATEST = (18, 0)

EARLIEST = NORMAL_EARLIEST
LATEST = NORMAL_LATEST

ATTEMPTS_PER_ROUND = 5
ATTEMPT_GAP_SECS = 30
RETRY_MINS = 60

DEFAULT_PREP_MINUTES = 8
REFRESH_LEAD_TIME_SECS = DEFAULT_PREP_MINUTES * 60
PREP_STATE_LEAD_TIME_SECS = DEFAULT_PREP_MINUTES * 60
REFRESH_INTERVAL_SECS = 300

PROD_PORT = 9222
ISOLATED_PORT = 9222
PROD_PROFILE = SCRIPT_DIR / "ChromeProfile"
ISOLATED_PROFILE = PROD_PROFILE

EASTERN = pytz.timezone("America/New_York")
MONTHS = ["", "January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]

BOOKING_LOCK = asyncio.Lock()
STATE_LOCK = asyncio.Lock()

ACTIVE_HUNTS = set()
BOOKED_HUNTS = set()
ACTIVE_SATURDAY_TARGET = ""
ACTIVE_SUNDAY_TARGET = ""
PREP_WINDOW_ACTIVE = "0"
NEXT_BOOKING_WINDOW = ""


def load_env():
    if ENV_FILE.exists():
        with ENV_FILE.open() as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    os.environ[key.strip()] = val.strip()


load_env()
USERNAME = os.environ.get("GOLF_USERNAME", "")
PASSWORD = os.environ.get("GOLF_PASSWORD", "")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE)],
)
log = logging.getLogger("golf")

if not USERNAME or not PASSWORD:
    print("ERROR: GOLF_USERNAME and GOLF_PASSWORD are not set.")
    print(f"Create {ENV_FILE} with:")
    print("GOLF_USERNAME=your_username")
    print("GOLF_PASSWORD=your_password")
    raise SystemExit(1)


def now_et():
    return datetime.now(EASTERN)


def next_friday_7pm():
    now = now_et()
    days = (4 - now.weekday()) % 7
    t = now.replace(hour=19, minute=0, second=0, microsecond=0)
    if days == 0 and now >= t:
        days = 7
    return t + timedelta(days=days)


def next_saturday_7pm():
    now = now_et()
    days = (5 - now.weekday()) % 7
    t = now.replace(hour=19, minute=0, second=0, microsecond=0)
    if days == 0 and now >= t:
        days = 7
    return t + timedelta(days=days)


def saturday_two_weeks_out(friday):
    return friday + timedelta(days=15)


def sunday_two_weeks_out(saturday):
    return saturday + timedelta(days=15)


def thursday_midnight(friday):
    return (friday + timedelta(days=13)).replace(hour=23, minute=59, second=0, microsecond=0)


def friday_midnight(saturday):
    return (saturday + timedelta(days=13)).replace(hour=23, minute=59, second=0, microsecond=0)


def most_recent_friday_7pm(ref=None):
    ref = ref or now_et()
    days_back = (ref.weekday() - 4) % 7
    t = ref.replace(hour=19, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    if t > ref:
        t -= timedelta(days=7)
    return t


def most_recent_saturday_7pm(ref=None):
    ref = ref or now_et()
    days_back = (ref.weekday() - 5) % 7
    t = ref.replace(hour=19, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    if t > ref:
        t -= timedelta(days=7)
    return t


def deadline_for_target(target, day_label):
    target_midnight = target.replace(hour=0, minute=0, second=0, microsecond=0)
    if day_label == "Saturday":
        return (target_midnight - timedelta(days=2)).replace(hour=23, minute=59, second=0, microsecond=0)
    if day_label == "Sunday":
        return (target_midnight - timedelta(days=2)).replace(hour=23, minute=59, second=0, microsecond=0)
    raise ValueError(f"Unsupported day label: {day_label}")


def parse_target_date(value):
    dt = datetime.strptime(value, "%Y-%m-%d")
    return EASTERN.localize(dt)


def label_for_target(target, allow_any=False):
    if target.weekday() == 5:
        return "Saturday"
    if target.weekday() == 6:
        return "Sunday"
    if allow_any:
        return target.strftime("%A")
    raise ValueError(f"Target must be Saturday or Sunday, got {target:%A %Y-%m-%d}")


def secs_until(dt):
    return max(0.0, (dt - now_et()).total_seconds())


def hunt_key(day_label, target):
    return f"{day_label}:{target.strftime('%Y-%m-%d')}"


def key_date(key, prefix):
    if key.startswith(prefix + ":"):
        return key.split(":", 1)[1]
    return ""


def parse_hhmm(value):
    if not re.match(r"^\d{2}:\d{2}$", value or ""):
        raise argparse.ArgumentTypeError("Use HH:MM 24-hour format, e.g. 07:00 or 15:30")
    h, m = value.split(":")
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise argparse.ArgumentTypeError("Invalid time. Use HH:MM 24-hour format.")
    return h, m


def parse_tee_window(value):
    if not value or "-" not in value:
        raise argparse.ArgumentTypeError("Use HH:MM-HH:MM format, e.g. 15:00-15:30")
    start, end = value.split("-", 1)
    start_t = parse_hhmm(start)
    end_t = parse_hhmm(end)
    if start_t > end_t:
        raise argparse.ArgumentTypeError("tee-window start must be before end")
    return start_t, end_t


def today_or_tomorrow_at(hhmm):
    h, m = parse_hhmm(hhmm)
    t = now_et().replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= now_et():
        t += timedelta(days=1)
    return t


def compute_state_values():
    active_count = len(ACTIVE_HUNTS)
    booked_saturdays = sorted(filter(None, [key_date(k, "Saturday") for k in BOOKED_HUNTS]))
    booked_sundays = sorted(filter(None, [key_date(k, "Sunday") for k in BOOKED_HUNTS]))
    booked_saturday = booked_saturdays[-1] if booked_saturdays else ""
    booked_sunday = booked_sundays[-1] if booked_sundays else ""

    current_pair_booked = (
        bool(ACTIVE_SATURDAY_TARGET)
        and bool(ACTIVE_SUNDAY_TARGET)
        and ACTIVE_SATURDAY_TARGET in booked_saturdays
        and ACTIVE_SUNDAY_TARGET in booked_sundays
    )
    both_booked = "1" if current_pair_booked and active_count == 0 else "0"

    return {
        "ACTIVE_SATURDAY": ACTIVE_SATURDAY_TARGET,
        "ACTIVE_SUNDAY": ACTIVE_SUNDAY_TARGET,
        "BOOKED_SATURDAY": booked_saturday,
        "BOOKED_SUNDAY": booked_sunday,
        "BOOKED_TARGETS": ",".join(sorted(BOOKED_HUNTS)),
        "ACTIVE_HUNTS": ",".join(sorted(ACTIVE_HUNTS)),
        "ACTIVE_HUNTS_COUNT": str(active_count),
        "CURRENT_PAIR_BOOKED": "1" if current_pair_booked else "0",
        "BOTH_BOOKED": both_booked,
        "PREP_WINDOW_ACTIVE": PREP_WINDOW_ACTIVE,
        "NEXT_BOOKING_WINDOW": NEXT_BOOKING_WINDOW,
        "UPDATED_AT": now_et().isoformat(),
    }


async def write_state(reason="state update"):
    async with STATE_LOCK:
        values = compute_state_values()
        try:
            with STATE_FILE.open("w") as f:
                for key, value in values.items():
                    f.write(f'{key}="{value}"\n')
            log.info(
                "🧾 State updated — %s | active=%s prep=%s current_pair_booked=%s both_booked=%s",
                reason,
                values["ACTIVE_HUNTS_COUNT"],
                values["PREP_WINDOW_ACTIVE"],
                values["CURRENT_PAIR_BOOKED"],
                values["BOTH_BOOKED"],
            )
        except Exception as e:
            log.warning("⚠️ Could not write state file %s: %s", STATE_FILE, e)


async def reset_new_cycle_state(saturday_target, sunday_target):
    global ACTIVE_SATURDAY_TARGET, ACTIVE_SUNDAY_TARGET, BOOKED_HUNTS
    ACTIVE_SATURDAY_TARGET = saturday_target.strftime("%Y-%m-%d")
    ACTIVE_SUNDAY_TARGET = sunday_target.strftime("%Y-%m-%d")
    BOOKED_HUNTS = {k for k in BOOKED_HUNTS if k in ACTIVE_HUNTS}
    await write_state("new weekly cycle")


async def register_hunt_start(key, isolated=False):
    if isolated:
        log.info("🧪 Isolated mode — not updating state for hunt start %s", key)
        return
    ACTIVE_HUNTS.add(key)
    await write_state(f"hunt started {key}")


async def register_hunt_finish(key, booked, isolated=False):
    if isolated:
        log.info("🧪 Isolated mode — not updating state for hunt finish %s booked=%s", key, booked)
        return
    ACTIVE_HUNTS.discard(key)
    if booked:
        BOOKED_HUNTS.add(key)
    await write_state(f"hunt finished {key} booked={booked}")


async def create_manual_chrome_hold():
    try:
        MANUAL_HOLD_FILE.write_text(f"manual isolated run active {now_et().isoformat()}\n")
        log.info("🧷 Manual Chrome hold enabled")
    except Exception as e:
        log.warning("⚠️ Could not create manual Chrome hold file: %s", e)


async def clear_manual_chrome_hold():
    try:
        if MANUAL_HOLD_FILE.exists():
            MANUAL_HOLD_FILE.unlink()
            log.info("🧷 Manual Chrome hold cleared")
    except Exception as e:
        log.warning("⚠️ Could not clear manual Chrome hold file: %s", e)


def notify(title: str, message: str):
    try:
        safe_title = title.replace('"', '\\"')
        safe_message = message.replace('"', '\\"')
        script = f'display notification "{safe_message}" with title "{safe_title}" sound name "Glass"'
        subprocess.run(["osascript", "-e", script], check=True)
        log.info("🔔 Notification sent — %s", title)
    except Exception as e:
        log.warning("🔕 Notification failed: %s", e)


def parse_time(text):
    m = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM)', text, re.IGNORECASE)
    if not m:
        return None
    h, mn, period = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    if period == "PM" and h != 12:
        h += 12
    if period == "AM" and h == 12:
        h = 0
    return h, mn


def in_window(h, mn):
    return EARLIEST <= (h, mn) <= LATEST


def time_window_label():
    def fmt(t):
        h, m = t
        period = "AM" if h < 12 else "PM"
        return f"{h % 12 or 12}:{m:02d} {period}"
    return f"{fmt(EARLIEST)}–{fmt(LATEST)}"


async def dismiss_timeout_popup(page):
    texts = ["OK", "Ok", "Close", "CLOSE", "Continue"]
    selectors = []
    for t in texts:
        selectors.extend([
            f"button:has-text('{t}')",
            f"a:has-text('{t}')",
            f".modal button:has-text('{t}')",
            f"[role='dialog'] button:has-text('{t}')",
        ])
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=1000):
                await btn.click()
                log.info("⚠️ Session timeout/modal popup dismissed")
                await page.wait_for_timeout(1000)
                return True
        except Exception:
            continue
    return False


async def page_looks_logged_in(page) -> bool:
    """Detect a truly logged-in/search-ready page.

    EZLinks can leave "login" in the URL hash even when logged in, so URL alone
    is not enough. But we also must avoid false positives where results are
    visible behind a logged-out overlay or top-right Sign In is visible.
    """
    try:
        # If Sign In is visible, treat as logged out even if tee cards are visible.
        for sel in ["text=Sign In", "a:has-text('Sign In')", "button:has-text('Sign In')", "text=SIGN IN"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=500):
                    return False
            except Exception:
                continue

        # Strongest signal: My Account means logged in.
        for sel in ["text=My Account", "button:has-text('My Account')", "a:has-text('My Account')"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=700):
                    return True
            except Exception:
                continue

        return False
    except Exception:
        return False


async def visible_sign_in_count(page) -> int:
    selectors = [
        "button:has-text('Sign In')",
        "a:has-text('Sign In')",
        "input[type='submit'][value*='Sign In']",
        "button:has-text('SIGN IN')",
        "a:has-text('SIGN IN')",
    ]
    total = 0
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(await loc.count()):
                try:
                    if await loc.nth(i).is_visible(timeout=500):
                        total += 1
                except Exception:
                    continue
        except Exception:
            continue
    return total


async def handle_cloudflare(page) -> bool:
    """Wait only for real Cloudflare/challenge pages.

    Do not treat the normal EZLinks login page as Cloudflare. Earlier versions
    matched generic words like "verify", which caused false waits while already
    sitting on the login page.
    """
    try:
        for attempt in range(1, 7):
            url = (page.url or "").lower()
            content = await page.content()
            lower = content.lower()
            title = ""
            try:
                title = (await page.title()).lower()
            except Exception:
                pass

            if "404" in url:
                log.warning("⚠️ EZLinks landed on 404 — returning to login")
                await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(5_000)
                await dismiss_timeout_popup(page)
                return True

            is_cloudflare = (
                "cloudflare" in lower
                or "challenges.cloudflare.com" in lower
                or "cf-challenge" in lower
                or "cf-turnstile" in lower
                or "checking your browser" in lower
                or "just a moment" in title
                or "just a moment" in lower
                or "verify you are human" in lower
            )

            if is_cloudflare:
                log.info("🌐 Cloudflare/verification detected — waiting 15 seconds (%d/6) ...", attempt)
                await page.wait_for_timeout(15_000)
                continue

            return True

        log.warning("⚠️ Cloudflare/verification still present after waiting")
    except Exception as e:
        log.debug("Cloudflare check skipped: %s", e)
    return False


async def recover_from_404(page) -> bool:
    try:
        if "404" in (page.url or ""):
            log.warning("⚠️ EZLinks landed on 404 — returning to login")
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            await page.wait_for_timeout(5_000)
            await dismiss_timeout_popup(page)
            return True
    except Exception as e:
        log.debug("404 recovery skipped: %s", e)
    return False


async def save_storage_state(page, reason="session ready"):
    """Save cookies/localStorage/sessionStorage after a successful login/session restore."""
    try:
        await page.context.storage_state(path=str(STORAGE_STATE_FILE))
        log.info("💾 Saved browser session state — %s", reason)
    except Exception as e:
        log.debug("Storage state save skipped: %s", e)


async def load_storage_state_into_context(page):
    """Load saved cookies into the current CDP browser context when possible.

    ChromeProfile remains primary. This is a secondary backup for cookies/local
    storage captured after successful login.
    """
    try:
        if not STORAGE_STATE_FILE.exists():
            return False

        import json
        data = json.loads(STORAGE_STATE_FILE.read_text())

        cookies = data.get("cookies", [])
        if cookies:
            await page.context.add_cookies(cookies)
            log.info("🍪 Loaded %d saved cookies from storage state", len(cookies))

        # localStorage restore for the current origin is best-effort. It only works
        # after the page is on the target domain, and is not required for cookies.
        origins = data.get("origins", [])
        for origin in origins:
            if "ezlinksgolf.com" not in origin.get("origin", ""):
                continue
            local_storage = origin.get("localStorage", [])
            if local_storage:
                await page.evaluate(
                    """items => {
                        for (const item of items) {
                            try { localStorage.setItem(item.name, item.value); } catch (e) {}
                        }
                    }""",
                    local_storage,
                )
                log.info("💾 Restored %d localStorage entries", len(local_storage))

        return bool(cookies or data.get("origins"))
    except Exception as e:
        log.debug("Storage state load skipped: %s", e)
        return False


async def try_saved_cookie_session(page) -> bool:
    """Try to use the persistent ChromeProfile cookies/session before logging in.

    This avoids unnecessary login submits, which are what often trigger
    Cloudflare -> 404 -> login loops.
    """
    try:
        await load_storage_state_into_context(page)

        if await page_looks_logged_in(page):
            log.info("🍪 Saved session already active")
            await save_storage_state(page, "existing logged-in page")
            return True

        log.info("🍪 Trying saved ChromeProfile session before login ...")

        # First try current tab without navigation.
        await page.wait_for_timeout(1_000)
        if await page_looks_logged_in(page):
            log.info("🍪 Saved session restored from current tab")
            await save_storage_state(page, "current tab")
            return True

        # Then try the stable search URL once. If cookies are valid, this should
        # land on the logged-in search UI without username/password login.
        await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4_000)
        await dismiss_timeout_popup(page)

        if await page_looks_logged_in(page):
            log.info("🍪 Saved session restored from ChromeProfile cookies")
            await save_storage_state(page, "ChromeProfile cookies")
            return True

        if "404" in (page.url or ""):
            log.warning("⚠️ Saved session route landed on 404 — cookies may be expired")
            return False

        return False

    except Exception as e:
        log.debug("Saved cookie session check failed: %s", e)
        return False


async def login_if_needed(page) -> bool:
    try:
        await dismiss_timeout_popup(page)

        # 1) Prefer real logged-in UI, even if URL still contains "login".
        if await page_looks_logged_in(page):
            log.info("✅ Logged-in/search page detected")
            await save_storage_state(page, "logged-in page detected")
            return True

        # 2) Try saved cookies/session before submitting credentials.
        if await try_saved_cookie_session(page):
            return True

        # 3) If not logged in, proceed with normal login.
        if "login" not in page.url.lower() and await visible_sign_in_count(page) == 0:
            # Page is not clearly login, not clearly logged in. Try login anyway.
            log.info("🔐 Session not confirmed — going to login")
        else:
            log.info("🔐 Session appears logged out — login required")

        log.info("🔐 Login needed — signing in ...")

        # If top-right Sign In is visible, click it first.
        for sel in [
            "text=Sign In",
            "a:has-text('Sign In')",
            "button:has-text('Sign In')",
            "text=SIGN IN",
        ]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=2_000):
                    await el.click()
                    log.info("🔐 Sign In clicked")
                    await page.wait_for_timeout(3_000)
                    await dismiss_timeout_popup(page)
                    break
            except Exception:
                continue

        if await page_looks_logged_in(page):
            log.info("✅ Logged-in/search page detected after Sign In check")
            return True

        if "login" not in (page.url or "").lower():
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            await page.wait_for_timeout(3_000)
            await dismiss_timeout_popup(page)

        username_visible = False
        password_visible = False

        for sel in ["input[type='email']", "input[type='text']", "input[name='username']"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=1_000):
                    username_visible = True
                    break
            except Exception:
                continue

        try:
            password_visible = await page.locator("input[type='password']").first.is_visible(timeout=1_000)
        except Exception:
            password_visible = False

        # Only wait on Cloudflare if the actual login form is not visible.
        if not (username_visible and password_visible):
            if await page_looks_logged_in(page):
                log.info("✅ Logged-in/search page detected")
                return True
            await handle_cloudflare(page)
            await recover_from_404(page)

        if await page_looks_logged_in(page):
            log.info("✅ Logged-in/search page detected")
            return True

        filled_user = False
        for sel in ["input[type='email']", "input[type='text']", "input[name='username']"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=2_000):
                    await el.fill(USERNAME)
                    filled_user = True
                    log.info("   ✅ Username filled")
                    break
            except Exception:
                continue

        filled_pass = False
        try:
            pw = page.locator("input[type='password']").first
            if await pw.is_visible(timeout=2_000):
                await pw.fill(PASSWORD)
                filled_pass = True
                log.info("   ✅ Password filled")
        except Exception:
            pass

        if not filled_user or not filled_pass:
            if await page_looks_logged_in(page):
                log.info("✅ Logged-in/search page detected")
                return True
            log.warning("⚠️ Login fields not visible; current URL: %s", page.url)
            return False

        clicked = False
        for sel in [
            "button[type='submit']",
            "button:has-text('Login')",
            "button:has-text('LOG IN')",
            "button:has-text('Sign In')",
            "button:has-text('SIGN IN')",
            "input[type='submit']",
        ]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=2_000):
                    await el.click()
                    clicked = True
                    log.info("🚪 Login submitted")
                    break
            except Exception:
                continue

        if not clicked:
            log.warning("⚠️ Login submit button not visible")
            return False

        await page.wait_for_timeout(5_000)

        # If login worked, stop here. Do NOT keep waiting on Cloudflare
        # after logged-in UI is visible.
        if await page_looks_logged_in(page):
            log.info("✅ Logged-in/search page detected after login submit")
            await save_storage_state(page, "login submit")
            return True

        await handle_cloudflare(page)
        await recover_from_404(page)
        await dismiss_timeout_popup(page)

        log.info("🌐 Current URL: %s", page.url)
        return await page_looks_logged_in(page) or "login" not in page.url.lower()

    except Exception as e:
        log.warning("⚠️ Login attempt failed: %s", e)
        return False


def hide_chrome_background():
    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to set visible to false'],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log.info("🌙 Chrome hidden in background")
    except Exception as e:
        log.debug("Chrome hide skipped: %s", e)


def open_isolated_chrome():
    PROD_PROFILE.mkdir(parents=True, exist_ok=True)

    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

    subprocess.Popen([
        chrome,
        f"--remote-debugging-port={PROD_PORT}",
        f"--user-data-dir={PROD_PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        LOGIN_URL,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    log.info("🌐 Chrome launched with automation profile: %s", PROD_PROFILE)
    hide_chrome_background()


async def close_isolated_chrome():
    # Manual/isolated uses the same automation Chrome/profile.
    # Do not close it here; chrome_start.sh controls lifecycle.
    log.info("🌐 Leaving automation Chrome running in background; chrome_start.sh controls lifecycle")


async def connect_chrome(p, isolated=False):
    port = PROD_PORT

    if isolated:
        for attempt in range(1, 7):
            try:
                log.info("🔌 Connecting to Chrome on port %s ...", port)
                browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
                log.info("✅ Connected to Chrome on port %s", port)
                return browser
            except Exception:
                if attempt == 1:
                    log.info("🌐 Chrome not reachable — launching automation Chrome on port %s ...", port)
                    open_isolated_chrome()
                else:
                    log.info("⏳ Waiting for Chrome debugger (attempt %d/6) ...", attempt)
                await asyncio.sleep(5)

        log.info("🔌 Final Chrome connect attempt on port %s ...", port)
        browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
        log.info("✅ Connected to Chrome on port %s", port)
        return browser

    log.info("🔌 Connecting to Chrome on port %s ...", port)
    browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
    log.info("✅ Connected to Chrome on port %s", port)
    return browser


async def find_golf_page(browser):
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if "ezlinksgolf" in (pg.url or ""):
                log.info("🧭 Using existing golf tab")
                return pg

    contexts = browser.contexts
    if contexts:
        page = await contexts[0].new_page()
    else:
        ctx = await browser.new_context()
        page = await ctx.new_page()

    log.info("🆕 No golf tab found — opened a new golf tab")
    return page


async def set_search_date(page, target: datetime) -> bool:
    target_month = target.month
    target_year = target.year
    target_day = target.day
    target_str = target.strftime("%m/%d/%Y")

    log.info("📅 Setting date to %s ...", target_str)
    await dismiss_timeout_popup(page)

    date_opened = False
    for sel in ["input[type='text']", "input[class*='date']", ".date-input", "[class*='date'] input", "input"]:
        try:
            els = page.locator(sel)
            for i in range(await els.count()):
                el = els.nth(i)
                val = await el.get_attribute("value") or ""
                if "/" in val:
                    await el.click()
                    date_opened = True
                    break
            if date_opened:
                break
        except Exception:
            continue

    if not date_opened:
        for sel in ["[class*='calendar']", "[class*='datepicker']", "button[class*='date']"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=2_000):
                    await el.click()
                    date_opened = True
                    break
            except Exception:
                continue

    await page.wait_for_timeout(1_500)

    for i in range(await page.locator("select").count()):
        s = page.locator("select").nth(i)
        try:
            opts = await s.locator("option").all_inner_texts()
            if any(m in opts for m in MONTHS[1:]):
                await s.select_option(MONTHS[target_month])
                log.info("   ✅ Month = %s", MONTHS[target_month])
                break
        except Exception:
            continue

    await page.wait_for_timeout(400)

    for i in range(await page.locator("select").count()):
        s = page.locator("select").nth(i)
        try:
            opts = await s.locator("option").all_inner_texts()
            if any(str(target_year) in o for o in opts):
                await s.select_option(str(target_year))
                log.info("   ✅ Year = %d", target_year)
                break
        except Exception:
            continue

    await page.wait_for_timeout(400)

    for sel in [
        f"td:has-text('{target_day}')",
        f"button:has-text('{target_day}')",
        f"div[class*='day']:has-text('{target_day}')",
        f"span:has-text('{target_day}')",
    ]:
        try:
            els = page.locator(sel)
            for j in range(await els.count()):
                el = els.nth(j)
                if (await el.inner_text()).strip() == str(target_day):
                    await el.click()
                    log.info("   ✅ Day %d clicked", target_day)
                    await page.wait_for_timeout(3_000)
                    return True
        except Exception:
            continue

    log.warning("⚠️ Could not click day %d", target_day)
    await page.wait_for_timeout(3_000)
    return False


async def refresh_page_by_date_flip(page):
    today = now_et().replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)

    log.info("🔄 Refreshing page by date flip: %s → %s → %s",
             today.strftime("%m/%d/%Y"), tomorrow.strftime("%m/%d/%Y"), today.strftime("%m/%d/%Y"))

    await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_timeout(2_000)
    await handle_cloudflare(page)
    await recover_from_404(page)
    await dismiss_timeout_popup(page)

    if "login" in page.url.lower() or await visible_sign_in_count(page) > 0:
        log.info("🔐 Session check triggered during refresh — logging in")
        ok = await login_if_needed(page)
        if not ok:
            log.warning("⚠️ Page refresh skipped because login failed")
            return False
        await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(2_000)
        await dismiss_timeout_popup(page)

    ok_tomorrow = await set_search_date(page, tomorrow)
    await page.wait_for_timeout(1_000)
    ok_today = await set_search_date(page, today)
    await page.wait_for_timeout(1_000)

    if ok_tomorrow and ok_today:
        log.info("✨ Page refreshed successfully — session active")
        return True

    log.warning("⚠️ Page refresh partially failed: tomorrow=%s today=%s", ok_tomorrow, ok_today)
    return False


async def refresh_page(isolated=False):
    async with async_playwright() as p:
        try:
            browser = await connect_chrome(p, isolated=isolated)
            page = await find_golf_page(browser)
            return await refresh_page_by_date_flip(page)
        except Exception as e:
            log.debug("Refresh skipped — Chrome not running or tab unavailable: %s", e)
            return False


async def ensure_logged_in_before_action(page, reason="action") -> bool:
    """Hard gate before interacting with booking controls.

    Prevents the script from setting players/date/clicking VIEW while the page is
    actually logged out or showing Sign In.
    """
    await dismiss_timeout_popup(page)

    if await page_looks_logged_in(page):
        return True

    if await visible_sign_in_count(page) > 0 or "login" in (page.url or "").lower():
        log.info("🔐 Not logged in before %s — logging in first", reason)
        return await login_if_needed(page)

    log.warning("⚠️ Could not confirm logged-in page before %s; current URL: %s", reason, page.url)
    return await login_if_needed(page)


async def attempt_booking(target: datetime, isolated=False, dry_run=False) -> bool:
    target_str = target.strftime("%m/%d/%Y")

    async with async_playwright() as p:
        try:
            browser = await connect_chrome(p, isolated=isolated)
        except Exception as e:
            log.error("❌ Could not connect to Chrome: %s", e)
            notify("Golf — Please Open Chrome", "Automation Chrome is not running.")
            return False

        page = await find_golf_page(browser)

        try:
            if isolated:
                log.info("🌐 Using existing golf tab for manual isolated booking")
            else:
                log.info("🌐 Opening search page for %s ...", target_str)
                await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(3_000)
                await handle_cloudflare(page)
                await recover_from_404(page)
                await dismiss_timeout_popup(page)

            if "login" in page.url.lower() or await visible_sign_in_count(page) > 0:
                log.info("🔐 Session appears logged out — re-login and retry")
                ok = await login_if_needed(page)
                if not ok:
                    log.error("❌ Re-login failed")
                    notify("Golf Scheduler — Login Needed", "Could not auto-login. Please check the Chrome golf tab.")
                    return False
                await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(3_000)
                await handle_cloudflare(page)
                await recover_from_404(page)
                await dismiss_timeout_popup(page)

            if not await ensure_logged_in_before_action(page, "booking controls"):
                log.warning("⚠️ Login not ready — ending this attempt")
                return False

            log.info("✅ Search page ready and logged in")

            log.info("👥 Setting players to 2 ...")
            try:
                btn = page.locator("#players-button")
                await btn.wait_for(state="visible", timeout=5_000)
                await btn.click()
                await page.wait_for_timeout(800)
                items = page.locator("ul[aria-labelledby='players-button'] li")
                for i in range(await items.count()):
                    li = items.nth(i)
                    if (await li.inner_text()).strip() == "2":
                        await li.click()
                        log.info("   ✅ Players set to 2")
                        break
            except Exception as e:
                log.warning("⚠️ Players error: %s", e)

            await page.wait_for_timeout(1_500)
            if not await ensure_logged_in_before_action(page, "setting target date"):
                log.warning("⚠️ Login lost before date selection — ending this attempt")
                return False
            await set_search_date(page, target)
            await dismiss_timeout_popup(page)

            if not await ensure_logged_in_before_action(page, "looking for tee times"):
                log.warning("⚠️ Login lost before tee-time scan — ending this attempt")
                return False

            log.info("🔎 Looking for tee time between %s ...", time_window_label())
            view_btns = page.locator("button:has-text('VIEW')")
            count = await view_btns.count()
            log.info("   Found %d VIEW buttons", count)

            booked = False
            slot_time = "unknown"

            for i in range(count):
                await dismiss_timeout_popup(page)
                btn = view_btns.nth(i)
                card_text = ""
                for levels in range(1, 6):
                    try:
                        js = "el => { let n = el; " + " n = n.parentElement;" * levels + " return n ? n.innerText : ''; }"
                        card_text = await btn.evaluate(js)
                        if re.search(r'\d{1,2}:\d{2}\s*(AM|PM)', card_text, re.IGNORECASE):
                            break
                    except Exception:
                        continue

                parsed = parse_time(card_text)
                if not parsed:
                    continue
                h, mn = parsed
                if not in_window(h, mn):
                    continue

                slot_time = f"{h % 12 or 12}:{mn:02d} {'AM' if h < 12 else 'PM'}"
                log.info("⛳ Slot found at %s", slot_time)

                if dry_run:
                    log.info("🧪 DRY RUN — stopping before clicking VIEW / booking")
                    notify("Golf Dry Run — Slot Found", f"Dry run found {target_str} at {slot_time}. No booking made.")
                    return False

                log.info("⛳ Booking now")
                await btn.scroll_into_view_if_needed()
                await btn.click()
                await page.wait_for_timeout(2_000)
                await dismiss_timeout_popup(page)

                rows = page.locator("text=Member")
                for k in range(await rows.count()):
                    el = rows.nth(k)
                    if "Weekday" not in await el.inner_text():
                        await el.click()
                        log.info("   ✅ Member selected")
                        break
                await page.wait_for_timeout(1_500)

                for sel in ["button:has-text('CONTINUE')", "button:has-text('Continue')"]:
                    try:
                        el = page.locator(sel).first
                        if await el.is_visible(timeout=4_000):
                            await el.click()
                            log.info("   ✅ First CONTINUE")
                            break
                    except Exception:
                        continue
                await page.wait_for_timeout(3_000)
                await dismiss_timeout_popup(page)

                for sel in ["button:has-text('CONTINUE')", "button:has-text('Continue')"]:
                    try:
                        el = page.locator(sel).first
                        if await el.is_visible(timeout=5_000):
                            await el.click()
                            log.info("   ✅ Second CONTINUE")
                            break
                    except Exception:
                        continue
                await page.wait_for_timeout(3_000)
                await dismiss_timeout_popup(page)

                for sel in [
                    "button:has-text('FINISH RESERVATION')",
                    "button:has-text('Finish Reservation')",
                    "button:has-text('FINISH')",
                    "a:has-text('FINISH RESERVATION')",
                ]:
                    try:
                        el = page.locator(sel).first
                        if await el.is_visible(timeout=5_000):
                            await el.click()
                            log.info("   ✅ FINISH RESERVATION")
                            booked = True
                            break
                    except Exception:
                        continue
                break

            if booked:
                log.info("🏆 Booking confirmed — %s at %s", target_str, slot_time)
                notify(
                    f"Golf Booking Confirmed — {target_str}",
                    f"Tee time booked!\nDate: {target_str}\nTime: {slot_time}\nPlayers: 2\nCourse: River Ridge Golf Club (NC)",
                )
            else:
                log.info("📭 No slot found in %s window for %s", time_window_label(), target_str)

            return booked

        except Exception as e:
            log.error("💥 Booking attempt error: %s", e, exc_info=True)
            return False


async def run_booking_window(target, deadline, day_label, isolated=False, dry_run=False):
    key = hunt_key(day_label, target)
    await register_hunt_start(key, isolated=isolated)

    booked = False
    try:
        log.info("🏁 Hunt started — %s %s | Deadline: %s ET",
                 day_label, target.strftime("%m/%d/%Y"), deadline.strftime("%A %Y-%m-%d %I:%M %p"))

        while not booked and now_et() < deadline:
            for attempt in range(1, ATTEMPTS_PER_ROUND + 1):
                if booked or now_et() >= deadline:
                    break

                log.info("🎯 %s %s — attempt %d/%d @ %s",
                         day_label, target.strftime("%m/%d/%Y"), attempt, ATTEMPTS_PER_ROUND,
                         now_et().strftime("%A %Y-%m-%d %I:%M:%S %p ET"))

                async with BOOKING_LOCK:
                    log.info("🔒 Browser reserved for %s %s", day_label, target.strftime("%m/%d/%Y"))
                    booked = await attempt_booking(target, isolated=isolated, dry_run=dry_run)
                    log.info("🔓 Browser released for %s %s", day_label, target.strftime("%m/%d/%Y"))

                if booked:
                    log.info("🎉 Success — %s %s booked", day_label, target.strftime("%m/%d/%Y"))
                    break

                if dry_run:
                    log.info("🧪 DRY RUN — ending after one scan")
                    return False

                if attempt < ATTEMPTS_PER_ROUND:
                    log.info("😴 No match yet for %s %s — retrying in %d seconds",
                             day_label, target.strftime("%m/%d/%Y"), ATTEMPT_GAP_SECS)
                    await asyncio.sleep(ATTEMPT_GAP_SECS)

            if booked:
                break

            next_retry = now_et() + timedelta(minutes=RETRY_MINS)
            if next_retry >= deadline:
                log.info("⏰ Past deadline — giving up on %s %s this hunt", day_label, target.strftime("%m/%d/%Y"))
                break

            log.info("🕒 Round complete — no %s %s slot yet. Next round in %d min @ %s ET",
                     day_label, target.strftime("%m/%d/%Y"), RETRY_MINS, next_retry.strftime("%A %I:%M %p"))
            await asyncio.sleep(secs_until(next_retry))

        if not booked:
            log.info("📭 No booking made — %s %s", day_label, target.strftime("%m/%d/%Y"))
            if not dry_run:
                notify(
                    f"No {day_label} Slot — {target.strftime('%m/%d/%Y')}",
                    f"No tee time found for {day_label}.",
                )

        return booked

    finally:
        await register_hunt_finish(key, booked, isolated=isolated)


async def run_manual_prep(prep_minutes, run_at, isolated=False):
    run_time = today_or_tomorrow_at(run_at)
    prep_start = run_time - timedelta(minutes=prep_minutes)

    now = now_et()

    if now < prep_start:
        log.info(
            "⏳ Prep scheduled — prep starts %s, booking runs %s",
            prep_start.strftime("%Y-%m-%d %I:%M:%S %p ET"),
            run_time.strftime("%Y-%m-%d %I:%M:%S %p ET"),
        )
        await asyncio.sleep((prep_start - now).total_seconds())
    else:
        log.info(
            "⏳ Prep start already reached — warmup starting now for run at %s",
            run_time.strftime("%Y-%m-%d %I:%M:%S %p ET"),
        )

    log.info("🌐 Chrome warmup only — isolated=%s", isolated)

    async with async_playwright() as p:
        browser = await connect_chrome(p, isolated=isolated)
        page = await find_golf_page(browser)

        # IMPORTANT:
        # Do NOT navigate/login/date-flip during prep anymore.
        # That was triggering Cloudflare and /404 loops.
        # Warmup now only ensures:
        #   - Chrome reachable
        #   - Golf tab exists
        #   - Browser session alive
        #
        # Actual navigation/search/login occurs at booking time only.

        try:
            await page.bring_to_front()
        except Exception:
            pass

        remaining = (run_time - now_et()).total_seconds()
        if remaining > 0:
            log.info("⏳ Warmup complete — waiting %.0f seconds until booking run", remaining)
            await asyncio.sleep(remaining)

    log.info("🚀 Prep complete — starting booking run")


async def manual_backfill(targets, isolated=False, dry_run=False, prep_minutes=None, run_at=None):
    if dry_run and not isolated:
        isolated = True

    if isolated:
        await create_manual_chrome_hold()

    try:
        log.info("═" * 60)
        log.info("⛳ Golf Scheduler — MANUAL MODE%s%s",
                 " — ISOLATED" if isolated else "",
                 " — DRY RUN" if dry_run else "")
        log.info("   Targets     : %s", ", ".join(t.strftime("%a %b %d %Y") for t in targets))
        log.info("   Time window : %s | Players: %s", time_window_label(), NUM_PLAYERS)
        log.info("   Attempts    : %dx, %d sec apart, then %d min",
                 ATTEMPTS_PER_ROUND, ATTEMPT_GAP_SECS, RETRY_MINS)
        log.info("   Prep        : %s", f"{prep_minutes} min" if prep_minutes else "none")
        log.info("   Run at      : %s", run_at or "now")
        log.info("═" * 60)

        if prep_minutes:
            await run_manual_prep(prep_minutes, run_at, isolated=isolated)

        tasks = []
        seen = set()
        for target in targets:
            day_label = label_for_target(target, allow_any=isolated)
            key = hunt_key(day_label, target)
            if key in seen:
                log.info("↩️ Skipping duplicate manual hunt: %s", key)
                continue
            seen.add(key)

            if isolated and day_label not in ("Saturday", "Sunday"):
                # Isolated mode is allowed to run real bookings against any date.
                # For non-weekend/manual dates, use a short manual deadline so the
                # run performs one normal 5-attempt round and then exits cleanly.
                deadline = now_et() + timedelta(minutes=10)
            else:
                deadline = deadline_for_target(target, day_label)
                if now_et() > deadline:
                    log.warning("⚠️ Deadline already passed for %s — running one immediate attempt anyway", key)
                    deadline = now_et() + timedelta(minutes=2)

            log.info("🚀 Starting manual hunt: %s", key)
            log.info("   Target  : %s %s", day_label, target.strftime("%Y-%m-%d"))
            log.info("   Deadline: %s Eastern", deadline.strftime("%A %Y-%m-%d %I:%M %p"))

            task = asyncio.create_task(run_booking_window(
                target, deadline, day_label, isolated=isolated, dry_run=dry_run
            ))
            task.add_done_callback(task_done_callback(key))
            tasks.append(task)

        if not tasks:
            log.info("No manual hunts to run")
            return

        await asyncio.gather(*tasks)
    finally:
        if isolated:
            await clear_manual_chrome_hold()
            await close_isolated_chrome()


def task_done_callback(key):
    def _done(task):
        try:
            result = task.result()
            log.info("✅ Hunt finished — %s | booked=%s", key, result)
        except asyncio.CancelledError:
            log.info("🛑 Hunt cancelled — %s", key)
        except Exception as e:
            log.error("💥 Hunt crashed — %s: %s", key, e, exc_info=True)
    return _done


async def main():
    global ACTIVE_SATURDAY_TARGET, ACTIVE_SUNDAY_TARGET, PREP_WINDOW_ACTIVE, NEXT_BOOKING_WINDOW

    next_fri = next_friday_7pm()
    next_sat = next_saturday_7pm()
    sat_target = saturday_two_weeks_out(next_fri)
    sun_target = sunday_two_weeks_out(next_sat)

    ACTIVE_SATURDAY_TARGET = sat_target.strftime("%Y-%m-%d")
    ACTIVE_SUNDAY_TARGET = sun_target.strftime("%Y-%m-%d")
    PREP_WINDOW_ACTIVE = "0"
    NEXT_BOOKING_WINDOW = ""
    await write_state("scheduler startup")

    log.info("═" * 60)
    log.info("⛳ Golf Scheduler — River Ridge Golf Club (NC)")
    log.info("   Next Saturday booking : %s (opens %s)",
             sat_target.strftime("%a %b %d %Y"), next_fri.strftime("%a %b %d @ 7PM ET"))
    log.info("   Next Sunday booking   : %s (opens %s)",
             sun_target.strftime("%a %b %d %Y"), next_sat.strftime("%a %b %d @ 7PM ET"))
    log.info("   Time window           : %s | Players: 2", time_window_label())
    log.info("   Attempts              : %dx, %d sec apart, then %d min",
             ATTEMPTS_PER_ROUND, ATTEMPT_GAP_SECS, RETRY_MINS)
    log.info("   Prep state            : PREP_WINDOW_ACTIVE=1 starts 8 minutes before booking")
    log.info("   Page refresh          : Date flip inside 8-minute prep window")
    log.info("   State file            : %s", STATE_FILE)
    log.info("═" * 60)

    last_refresh = 0
    active_tasks = {}

    while True:
        active_tasks = {k: v for k, v in active_tasks.items() if not v.done()}
        next_friday = next_friday_7pm()
        next_saturday = next_saturday_7pm()
        next_run = min(next_friday, next_saturday)
        wait_secs = secs_until(next_run)

        NEXT_BOOKING_WINDOW = next_run.strftime("%A %Y-%m-%d %I:%M %p Eastern")
        prep_now = "1" if wait_secs <= PREP_STATE_LEAD_TIME_SECS else "0"
        if PREP_WINDOW_ACTIVE != prep_now:
            PREP_WINDOW_ACTIVE = prep_now
            await write_state("prep window changed")

        if active_tasks:
            log.info("🧵 Active task objects: %s", ", ".join(sorted(active_tasks.keys())))
        if ACTIVE_HUNTS:
            log.info("🧵 Active hunts in state: %s", ", ".join(sorted(ACTIVE_HUNTS)))
        if BOOKED_HUNTS:
            log.info("🏆 Booked hunts: %s", ", ".join(sorted(BOOKED_HUNTS)))

        log.info("⏳ Next booking window: %s Eastern (%.1f hrs away)",
                 next_run.strftime("%A %Y-%m-%d %I:%M %p"), wait_secs / 3600)

        while secs_until(next_run) > 0:
            remaining = secs_until(next_run)
            active_tasks = {k: v for k, v in active_tasks.items() if not v.done()}

            NEXT_BOOKING_WINDOW = next_run.strftime("%A %Y-%m-%d %I:%M %p Eastern")
            prep_now = "1" if remaining <= PREP_STATE_LEAD_TIME_SECS else "0"
            if PREP_WINDOW_ACTIVE != prep_now:
                PREP_WINDOW_ACTIVE = prep_now
                await write_state("prep window changed")

            should_refresh = remaining <= REFRESH_LEAD_TIME_SECS
            now_ts = asyncio.get_event_loop().time()

            if should_refresh and (now_ts - last_refresh > REFRESH_INTERVAL_SECS or last_refresh == 0):
                async with BOOKING_LOCK:
                    log.info("🔄 Refreshing page — inside 8-minute prep window")
                    await refresh_page(isolated=False)
                last_refresh = asyncio.get_event_loop().time()
            elif not should_refresh and int(remaining) % 1800 < 60:
                log.info("💤 Page refresh paused — resumes 8 minutes before next booking window")

            await asyncio.sleep(300 if remaining > 300 else min(remaining, 30))

        trigger_now = now_et()
        is_friday = trigger_now.weekday() == 4
        is_saturday = trigger_now.weekday() == 5

        PREP_WINDOW_ACTIVE = "0"
        await write_state("booking window reached")

        if is_friday:
            target = saturday_two_weeks_out(trigger_now)
            deadline = thursday_midnight(trigger_now)
            day_label = "Saturday"
            companion_sunday = sunday_two_weeks_out(next_saturday_7pm())
            await reset_new_cycle_state(target, companion_sunday)

        elif is_saturday:
            target = sunday_two_weeks_out(trigger_now)
            deadline = friday_midnight(trigger_now)
            day_label = "Sunday"
            ACTIVE_SUNDAY_TARGET = target.strftime("%Y-%m-%d")
            await write_state("Sunday target opened")

        else:
            await asyncio.sleep(90)
            continue

        key = hunt_key(day_label, target)
        log.info("")
        log.info("🚀 BOOKING WINDOW OPEN — %s", day_label.upper())
        log.info("   Target  : %s %s", day_label, target.strftime("%Y-%m-%d"))
        log.info("   Deadline: %s Eastern", deadline.strftime("%A %Y-%m-%d %I:%M %p"))
        log.info("")

        if key in active_tasks and not active_tasks[key].done():
            log.info("↩️ Hunt already running for %s — not starting duplicate", key)
        else:
            task = asyncio.create_task(run_booking_window(target, deadline, day_label))
            task.add_done_callback(task_done_callback(key))
            active_tasks[key] = task
            log.info("🧵 Started concurrent hunt task: %s", key)

        await asyncio.sleep(90)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="EZLinks golf tee-time scheduler")
    parser.add_argument("--booking-date", metavar="YYYY-MM-DD",
                        help="Manual target date. Must be Saturday or Sunday.")
    parser.add_argument("--tee-window", type=parse_tee_window, metavar="HH:MM-HH:MM",
                        help="Manual tee-time search window, e.g. 15:00-15:30.")
    parser.add_argument("--run-at", metavar="HH:MM",
                        help="Manual booking run time today/tomorrow, e.g. 09:59.")
    parser.add_argument("--prep", nargs="?", const=DEFAULT_PREP_MINUTES, type=int,
                        help="Manual prep before run. No value defaults to 8 minutes. Example: --prep or --prep 5.")

    parser.add_argument("--isolated", action="store_true",
                        help="Use isolated Chrome on port 9223 and do not update state.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Use isolated mode, find a slot, and stop before booking.")
    args = parser.parse_args()

    if args.tee_window:
        EARLIEST, LATEST = args.tee_window

    if args.booking_date:
        if not args.tee_window:
            EARLIEST = BACKFILL_EARLIEST
            LATEST = BACKFILL_LATEST

        target = parse_target_date(args.booking_date)
        asyncio.run(manual_backfill(
            [target],
            isolated=args.isolated or args.dry_run,
            dry_run=args.dry_run,
            prep_minutes=args.prep,
            run_at=args.run_at,
        ))
    else:
        if args.prep or args.run_at or args.isolated or args.dry_run or args.tee_window:
            parser.error("--prep, --run-at, --isolated, --dry-run, and --tee-window require --booking-date")
        asyncio.run(main())
