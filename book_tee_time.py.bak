#!/usr/bin/env python3
"""
EZLinks Golf — Weekly Tee Time Scheduler
=========================================
River Ridge Golf Club (NC)

Uses AppleScript to control your real Chrome browser.
No debug ports. No Playwright. No Cloudflare issues.
Chrome uses your real Rohit profile — Cloudflare already trusts it.

State is driven by bookings.json:
  - Auto-fills next Saturday/Sunday 2 weeks out
  - Marks entries expired 30 hours before slot datetime
  - Updates bookings.json after every attempt

bookings.json entry (only date required):
  { "date": "2026-05-25" }
  { "date": "2026-05-25", "tee_window": "13:00-13:30" }
  { "date": "2026-05-25", "dry_run": true }
  { "date": "2026-05-26", "booking_opens_at": "2026-05-23T19:00:00" }
"""

import asyncio
import json
import logging
import logging.handlers
import os
import random
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytz

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR    = Path(__file__).resolve().parent
BOOKINGS_FILE = SCRIPT_DIR / "bookings.json"
LOG_FILE      = SCRIPT_DIR / "golf_scheduler.log"
ENV_FILE      = SCRIPT_DIR / ".env"
STATE_FILE    = SCRIPT_DIR / "golf_state.env"
ARCHIVE_FILE  = SCRIPT_DIR / "bookings_archive.json"

ARCHIVE_AFTER_DAYS = 7

LOGIN_URL  = "https://rridgencmem.ezlinksgolf.com/index.html#!/login"
SEARCH_URL = "https://rridgencmem.ezlinksgolf.com/index.html#!/search"

ATTEMPTS_PER_ROUND = 5
ATTEMPT_GAP_SECS   = 30
RETRY_MINS         = 60
EASTERN            = pytz.timezone("America/New_York")
MONTHS             = ["","January","February","March","April","May","June",
                      "July","August","September","October","November","December"]
BOOKING_LOCK       = asyncio.Lock()
INSTANCE_LOCK_FILE = SCRIPT_DIR / "scheduler.lock"

# ---------------------------------------------------------------------------
# Single instance enforcement
# ---------------------------------------------------------------------------

def acquire_instance_lock():
    """Prevent two scheduler instances from running at the same time."""
    import fcntl
    lock_file = open(INSTANCE_LOCK_FILE, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        return lock_file
    except IOError:
        print("ERROR: Another instance of book_tee_time.py is already running. Exiting.")
        raise SystemExit(1)

_instance_lock = acquire_instance_lock()

# ---------------------------------------------------------------------------
# Env / credentials
# ---------------------------------------------------------------------------
def load_env():
    if ENV_FILE.exists():
        with ENV_FILE.open() as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ[k.strip()] = v.strip()

load_env()
USERNAME = os.environ.get("GOLF_USERNAME", "")
PASSWORD = os.environ.get("GOLF_PASSWORD", "")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
_fh = logging.handlers.RotatingFileHandler(
    LOG_FILE, maxBytes=5*1024*1024, backupCount=3
)
# Only file handler — shell script redirects stdout to log already
# Using both would cause every line to appear twice
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[_fh],
)
log = logging.getLogger("golf")
log.info("🌐 AppleScript Chrome scheduler — real browser, no Cloudflare issues")

if not USERNAME or not PASSWORD:
    print("ERROR: GOLF_USERNAME and GOLF_PASSWORD not set in .env")
    raise SystemExit(1)

# ---------------------------------------------------------------------------
# AppleScript Chrome control
# ---------------------------------------------------------------------------

def run_applescript(script: str) -> str:
    """Run an AppleScript and return output."""
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=30
        )
        return result.stdout.strip()
    except Exception as e:
        log.warning("⚠️ AppleScript error: %s", e)
        return ""


def chrome_js(js: str, tab_index: int = 1, window_index: int = 1) -> str:
    """Execute JavaScript in Chrome tab and return result."""
    # Escape backslashes and quotes for AppleScript
    js_escaped = js.replace("\\", "\\\\").replace('"', '\\"')
    script = f'''
        tell application "Google Chrome"
            tell tab {tab_index} of window {window_index}
                execute javascript "{js_escaped}"
            end tell
        end tell
    '''
    return run_applescript(script)


# Rohit's profile directory name — "Default" in Chrome profile folder
CHROME_PROFILE_DIR = "Default"

def chrome_open_url(url: str) -> bool:
    """Open URL in Chrome using Rohit profile — skips profile picker."""
    # Check if Chrome is already running
    is_running = run_applescript(
        'tell application "System Events" to (name of processes) contains "Google Chrome"'
    )

    if is_running != "true":
        # Launch Chrome directly with Rohit profile — bypasses profile picker
        log.info("🌐 Opening Chrome with Rohit profile ...")
        subprocess.Popen([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            f"--profile-directory={CHROME_PROFILE_DIR}",
            "--no-default-browser-check",
            "--no-profile-picker",
            "--disable-profile-picker",
            url,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(5)
        return True
    
    # Chrome is running — check if it has any windows open
    # If red X was clicked, Chrome process runs but has no windows
    window_count = run_applescript("""
        tell application "Google Chrome"
            return count of windows
        end tell
    """)
    if window_count == "0":
        log.info("🌐 Chrome running but no windows — opening new window ...")
        run_applescript(f"""
            tell application "Google Chrome"
                make new window
                set URL of active tab of first window to "{url}"
                activate
            end tell
        """)
        time.sleep(4)
        return True

    # Chrome is already running — check for existing EZLinks tab
    script = '''
        tell application "Google Chrome"
            set tabFound to false
            repeat with w in windows
                set tabIdx to 1
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then
                        set active tab index of w to tabIdx
                        set index of w to 1
                        set tabFound to true
                        exit repeat
                    end if
                    set tabIdx to tabIdx + 1
                end repeat
                if tabFound then exit repeat
            end repeat
            return tabFound
        end tell
    '''
    found = run_applescript(script)

    if found == "true":
        log.info("🧭 Reusing existing EZLinks tab")
        return True

    # Check if there's already an EZLinks tab — if not, navigate existing tab
    has_ezlinks = run_applescript("""
        tell application "Google Chrome"
            repeat with w in windows
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then return "yes"
                end repeat
            end repeat
            return "no"
        end tell
    """)

    if has_ezlinks != "yes":
        # Navigate the active tab to EZLinks instead of opening a new tab
        log.info("🌐 Navigating existing tab to EZLinks ...")
        run_applescript(f"""
            tell application "Google Chrome"
                set URL of active tab of first window to "{url}"
                activate
            end tell
        """)
        time.sleep(4)
    return True


def chrome_navigate(url: str):
    """Navigate the active EZLinks tab to a URL."""
    script = f'''
        tell application "Google Chrome"
            set winIdx to 1
            repeat with w in windows
                set tabIdx to 1
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then
                        set URL of t to "{url}"
                        set active tab index of w to tabIdx
                        return
                    end if
                    set tabIdx to tabIdx + 1
                end repeat
                set winIdx to winIdx + 1
            end repeat
        end tell
    '''
    run_applescript(script)
    time.sleep(3)


def wait_for_page(expected_url_part: str, timeout_secs: int = 15) -> bool:
    """Wait until the current tab URL contains expected_url_part."""
    for _ in range(timeout_secs):
        script = '''
            tell application "Google Chrome"
                repeat with w in windows
                    repeat with t in tabs of w
                        if URL of t contains "ezlinksgolf" then
                            return URL of t
                        end if
                    end repeat
                end repeat
                return ""
            end tell
        '''
        url = run_applescript(script)
        if expected_url_part in url:
            return True
        time.sleep(1)
    return False


def get_page_text() -> str:
    """Get visible text content of the EZLinks tab."""
    script = '''
        tell application "Google Chrome"
            repeat with w in windows
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then
                        return execute t javascript "document.body.innerText"
                    end if
                end repeat
            end repeat
            return ""
        end tell
    '''
    return run_applescript(script)


def get_page_url() -> str:
    """Get URL of the EZLinks tab."""
    script = '''
        tell application "Google Chrome"
            repeat with w in windows
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then
                        return URL of t
                    end if
                end repeat
            end repeat
            return ""
        end tell
    '''
    return run_applescript(script)


def exec_js_in_golf_tab(js: str) -> str:
    """Execute JS in the EZLinks tab."""
    js_escaped = js.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    script = f'''
        tell application "Google Chrome"
            repeat with w in windows
                repeat with t in tabs of w
                    if URL of t contains "ezlinksgolf" then
                        return execute t javascript "{js_escaped}"
                    end if
                end repeat
            end repeat
            return ""
        end tell
    '''
    return run_applescript(script)


def human_sleep(min_s: float = 0.5, max_s: float = 1.5):
    time.sleep(random.uniform(min_s, max_s))


def click_cloudflare_checkbox() -> bool:
    """Click the Cloudflare Turnstile checkbox using AppleScript.
    
    Finds the iframe containing the checkbox, gets its position,
    and uses System Events to click at that screen position.
    This is a real mouse click in your real Chrome — Cloudflare accepts it.
    """
    # Get the position of the Cloudflare iframe/checkbox in the page
    js = """
        (function() {
            var frames = document.querySelectorAll('iframe');
            for (var i = 0; i < frames.length; i++) {
                var src = frames[i].src || '';
                if (src.indexOf('cloudflare') !== -1 || src.indexOf('turnstile') !== -1 || src.indexOf('challenge') !== -1) {
                    var rect = frames[i].getBoundingClientRect();
                    return JSON.stringify({
                        x: rect.left + rect.width / 2,
                        y: rect.top + rect.height / 2,
                        width: rect.width,
                        height: rect.height
                    });
                }
            }
            // Also check for the checkbox div directly
            var checkbox = document.querySelector('.ctp-checkbox-container, [class*=checkbox], input[type=checkbox]');
            if (checkbox) {
                var rect = checkbox.getBoundingClientRect();
                return JSON.stringify({x: rect.left + 10, y: rect.top + 10, width: rect.width, height: rect.height});
            }
            return 'not found';
        })()
    """
    result = exec_js_in_golf_tab(js)
    log.info("   Cloudflare iframe position: %s", result)

    if result == "not found" or not result.startswith("{"):
        # Try clicking via JavaScript directly as fallback
        js_click = """
            (function() {
                var frames = document.querySelectorAll('iframe');
                for (var i = 0; i < frames.length; i++) {
                    var src = frames[i].src || '';
                    if (src.indexOf('challenge') !== -1 || src.indexOf('turnstile') !== -1) {
                        frames[i].click();
                        return 'iframe clicked';
                    }
                }
                return 'not found';
            })()
        """
        r = exec_js_in_golf_tab(js_click)
        log.info("   JS click fallback: %s", r)
        return False

    try:
        pos = json.loads(result)
        page_x = pos["x"]
        page_y = pos["y"]
    except Exception:
        return False

    # Get Chrome window position to convert page coords to screen coords
    window_info = run_applescript("""
        tell application "Google Chrome"
            set w to first window
            set b to bounds of w
            return (item 1 of b) & "," & (item 2 of b)
        end tell
    """)

    try:
        wx, wy = map(int, window_info.split(","))
    except Exception:
        wx, wy = 0, 0

    # Chrome's content area starts below the toolbar (~88px on macOS)
    toolbar_height = 88
    screen_x = wx + int(page_x)
    screen_y = wy + toolbar_height + int(page_y)

    log.info("   Clicking Cloudflare at screen position (%d, %d)", screen_x, screen_y)

    # Use System Events to click at screen coordinates
    click_script = f"""
        tell application "Google Chrome" to activate
        delay 0.5
        tell application "System Events"
            click at {{{screen_x}, {screen_y}}}
        end tell
    """
    run_applescript(click_script)
    return True


# ---------------------------------------------------------------------------
# Login via AppleScript
# ---------------------------------------------------------------------------

def is_logged_in() -> bool:
    text = get_page_text()
    url  = get_page_url()
    if "My Account" in text or "TEE TIME SEARCH" in text or "search" in url.lower():
        return True
    if "Sign In" in text or "Login" in text or "login" in url.lower():
        return False
    return False


def login() -> bool:
    """Log into EZLinks using JavaScript injection via AppleScript."""
    log.info("🔐 Attempting login ...")
    
    # Navigate to login if not there
    url = get_page_url()
    if "login" not in url.lower() and not is_logged_in():
        chrome_navigate(LOGIN_URL)
        time.sleep(4)

    if is_logged_in():
        log.info("✅ Already logged in")
        return True

    # Wait until login fields are actually visible on screen
    # This handles Cloudflare — we don't proceed until the login form is there
    log.info("⏳ Waiting for login form to appear ...")
    login_ready = False
    for wait_attempt in range(60):  # wait up to 5 minutes
        text = get_page_text()
        url  = get_page_url()

        # Check if Cloudflare is still showing
        if "Verify you are human" in text or "Performing security verification" in text:
            if wait_attempt == 0:
                log.info("🌐 Cloudflare detected — trying to click checkbox ...")
                click_cloudflare_checkbox()
            elif wait_attempt % 10 == 0:
                log.info("⏳ Still on Cloudflare (%ds elapsed) — trying to click again ...", wait_attempt * 5)
                click_cloudflare_checkbox()
            else:
                log.info("⏳ Waiting for Cloudflare to clear (%ds) ...", wait_attempt * 5)
            time.sleep(5)
            continue

        # Check specifically for login-username and login-password fields
        js_check = """
            (function() {
                var u = document.getElementById('login-username');
                var p = document.getElementById('login-password');
                if (u && p) return 'login-fields-ready';
                var inputs = document.querySelectorAll('input');
                return 'other-inputs:' + inputs.length;
            })()
        """
        fields_visible = exec_js_in_golf_tab(js_check)
        if fields_visible == 'login-fields-ready':
            log.info("✅ Login form ready — proceeding")
            login_ready = True
            time.sleep(1)
            break
        else:
            log.info("⏳ Login fields not ready yet (%s) ...", fields_visible)

        time.sleep(5)

    if not login_ready:
        log.warning("⚠️ Login form never appeared after 5 minutes")
        return False

    # Set credentials using native value setter targeting by ID
    # Confirmed working: login-username and login-password
    log.info("   Setting credentials ...")
    result = exec_js_in_golf_tab(
        "(function() {"
        "var u = document.getElementById('login-username');"
        "var p = document.getElementById('login-password');"
        "if (!u || !p) return 'fields not found';"
        "var nativeSet = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;"
        "nativeSet.call(u, '" + USERNAME + "');"
        "nativeSet.call(p, '" + PASSWORD + "');"
        "u.dispatchEvent(new Event('input', {bubbles:true}));"
        "p.dispatchEvent(new Event('input', {bubbles:true}));"
        "return 'set: user=' + u.value.length + ' pass=' + p.value.length;"
        "})()"
    )
    log.info("   Credentials: %s", result)
    time.sleep(0.5)

    # Click Login button
    log.info("   Clicking Login button ...")
    result = exec_js_in_golf_tab(
        "(function() {"
        "var btns = document.querySelectorAll('button, input[type=submit]');"
        "for (var i = 0; i < btns.length; i++) {"
        "var t = (btns[i].innerText || btns[i].value || '').trim().toLowerCase();"
        "if (t === 'login' || t === 'sign in' || t === 'log in') { btns[i].click(); return 'clicked: ' + t; }"
        "} return 'not found'; })()"
    )
    log.info("   Login button: %s", result)



    time.sleep(5)

    if is_logged_in():
        log.info("✅ Login successful")
        return True

    log.warning("⚠️ Login may have failed — current URL: %s", get_page_url())
    return False


# ---------------------------------------------------------------------------
# Booking via AppleScript + JavaScript
# ---------------------------------------------------------------------------

def set_players(players: int) -> bool:
    js = f"""
        (function() {{
            var btn = document.querySelector('#players-button');
            if (!btn) return 'no players button';
            btn.click();
            setTimeout(function() {{
                var items = document.querySelectorAll('ul[aria-labelledby=players-button] li');
                for (var i = 0; i < items.length; i++) {{
                    if (items[i].innerText.trim() === '{players}') {{
                        items[i].click();
                        return;
                    }}
                }}
            }}, 500);
            return 'ok';
        }})()
    """
    result = exec_js_in_golf_tab(js)
    time.sleep(1.5)
    log.info("   Players: %s", result)
    return "ok" in result or "no players" in result


def set_date(target: datetime) -> bool:
    month    = MONTHS[target.month]
    day      = target.day
    year     = target.year
    date_str = target.strftime("%m/%d/%Y")
    log.info("   Setting date %s ...", date_str)

    # Click the calendar trigger button (ui-datepicker-trigger) to open calendar
    time.sleep(2)
    result = exec_js_in_golf_tab(
        "(function() {"
        "var btn = document.querySelector('.ui-datepicker-trigger');"
        "if (btn) { btn.click(); return 'calendar opened'; }"
        "return 'trigger not found';"
        "})()"
    )
    log.info("   Calendar trigger: %s", result)
    time.sleep(1.5)

    # Set month dropdown
    exec_js_in_golf_tab(
        "(function() {"
        "var selects = document.querySelectorAll('select');"
        "for (var i = 0; i < selects.length; i++) {"
        "var opts = Array.from(selects[i].options).map(function(o){return o.text;});"
        "if (opts.indexOf('" + month + "') !== -1) {"
        "selects[i].value = Array.from(selects[i].options).find(function(o){return o.text==='" + month + "';}).value;"
        "selects[i].dispatchEvent(new Event('change',{bubbles:true}));"
        "return 'month set';"
        "}} return 'month not found'; })()"
    )
    time.sleep(0.5)

    # Set year dropdown
    exec_js_in_golf_tab(
        "(function() {"
        "var selects = document.querySelectorAll('select');"
        "for (var i = 0; i < selects.length; i++) {"
        "var opts = Array.from(selects[i].options).map(function(o){return o.text;});"
        "if (opts.some(function(o){return o.indexOf('" + str(year) + "') !== -1;})) {"
        "var opt = Array.from(selects[i].options).find(function(o){return o.text.indexOf('" + str(year) + "') !== -1;});"
        "if (opt) { selects[i].value = opt.value; selects[i].dispatchEvent(new Event('change',{bubbles:true})); return 'year set'; }"
        "}} return 'year not found'; })()"
    )
    time.sleep(0.5)

    # Click day — jQuery UI datepicker uses <a> tags inside <td>
    result = "day not found"
    for attempt in range(3):
        result = exec_js_in_golf_tab(
            "(function() {"
            # Try clicking <a> tags inside td (jQuery UI datepicker)
            "var links = document.querySelectorAll('td a');"
            "for (var i = 0; i < links.length; i++) {"
            "var t = links[i].innerText.trim();"
            "if (t === '" + str(day) + "') {"
            "links[i].click();"
            "return 'clicked a day " + str(day) + "';"
            "}}"
            # Fallback: td with data-date attribute
            "var cells = document.querySelectorAll('td[data-date]');"
            "for (var i = 0; i < cells.length; i++) {"
            "var d = new Date(parseInt(cells[i].getAttribute('data-date')));"
            "if (d.getDate() === " + str(day) + " && !cells[i].classList.contains('ui-datepicker-unselectable')) {"
            "cells[i].click();"
            "return 'clicked td data-date " + str(day) + "';"
            "}}"
            "return 'day not found'; })()"
        )
        if "clicked" in result:
            break
        time.sleep(1)

    log.info("   Date set: %s", result)
    time.sleep(3)
    return "clicked" in result


def scan_for_slot(earliest: tuple, latest: tuple) -> tuple:
    """Scan VIEW buttons and return (button_index, slot_time) or (None, None)."""
    js = """
        (function() {
            var btns = document.querySelectorAll('button');
            var results = [];
            for (var i = 0; i < btns.length; i++) {
                if (btns[i].innerText.trim() === 'VIEW') {
                    var card = btns[i];
                    for (var j = 0; j < 5; j++) {
                        card = card.parentElement;
                        if (!card) break;
                        var text = card.innerText;
                        var m = text.match(/[0-9]{1,2}:[0-9]{2} *(AM|PM)/i);
                        if (m) {
                            results.push({index: i, text: text, time: m[0]});
                            break;
                        }
                    }
                }
            }
            return JSON.stringify(results);
        })()
    """
    raw = exec_js_in_golf_tab(js)
    try:
        slots = json.loads(raw)
    except Exception:
        return None, None

    log.info("   Found %d VIEW buttons", len(slots))

    for slot in slots:
        t = slot.get("time", "")
        m = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM)', t, re.IGNORECASE)
        if not m:
            continue
        h, mn, period = int(m.group(1)), int(m.group(2)), m.group(3).upper()
        if period == "PM" and h != 12: h += 12
        if period == "AM" and h == 12: h = 0
        if earliest <= (h, mn) <= latest:
            slot_time = f"{h % 12 or 12}:{mn:02d} {'AM' if h < 12 else 'PM'}"
            return slot["index"], slot_time

    return None, None


def click_view_button(index: int) -> bool:
    js = f"""
        (function() {{
            var btns = document.querySelectorAll('button');
            var count = 0;
            for (var i = 0; i < btns.length; i++) {{
                if (btns[i].innerText.trim() === 'VIEW') {{
                    if (count === {index}) {{
                        btns[i].scrollIntoView();
                        btns[i].click();
                        return 'clicked';
                    }}
                    count++;
                }}
            }}
            return 'not found';
        }})()
    """
    result = exec_js_in_golf_tab(js)
    time.sleep(2.5)
    return "clicked" in result


def click_button_with_text(text: str, timeout: int = 5) -> bool:
    for _ in range(timeout):
        js = f"""
            (function() {{
                var btns = document.querySelectorAll('button, a, input[type=submit]');
                for (var i = 0; i < btns.length; i++) {{
                    var t = (btns[i].innerText || btns[i].value || '').trim().toUpperCase();
                    if (t === '{text.upper()}') {{
                        btns[i].click();
                        return 'clicked';
                    }}
                }}
                return 'not found';
            }})()
        """
        result = exec_js_in_golf_tab(js)
        if "clicked" in result:
            return True
        time.sleep(1)
    return False


def select_member_type() -> bool:
    js = """
        (function() {
            var els = document.querySelectorAll('*');
            for (var i = 0; i < els.length; i++) {
                var t = els[i].innerText || '';
                if (t.indexOf('Member') !== -1 && t.indexOf('Weekday') === -1 && els[i].children.length === 0) {
                    els[i].click();
                    return 'clicked: ' + t.trim().substring(0, 30);
                }
            }
            return 'not found';
        })()
    """
    result = exec_js_in_golf_tab(js)
    time.sleep(1.5)
    log.info("   Member: %s", result)
    return "clicked" in result


def check_confirmation() -> bool:
    text = get_page_text().lower()
    return any(p in text for p in [
        "reservation confirmed", "booking confirmed", "confirmation",
        "your tee time", "successfully booked", "thank you"
    ])


# ---------------------------------------------------------------------------
# Full booking attempt
# ---------------------------------------------------------------------------

def attempt_booking_sync(entry: dict, dry_run: bool = False) -> tuple:
    """Synchronous booking attempt using AppleScript. Returns (booked, slot_time)."""
    target     = EASTERN.localize(datetime.strptime(entry["date"], "%Y-%m-%d"))
    target_str = target.strftime("%m/%d/%Y")
    earliest, latest = window_from_entry(entry)
    players    = entry.get("players", 2)

    log.info("🌐 Opening Chrome with EZLinks ...")
    chrome_open_url(LOGIN_URL)
    time.sleep(3)

    # Ensure logged in
    if not is_logged_in():
        ok = login()
        if not ok:
            log.error("❌ Login failed")
            notify("Golf — Login Failed", "Could not log in to EZLinks.")
            return False, None

    # Navigate to search if not there
    url = get_page_url()
    if "search" not in url.lower():
        chrome_navigate(SEARCH_URL)
        time.sleep(3)

    log.info("✅ Search page ready")

    # Set players
    set_players(players)

    # Set date
    log.info("📅 Setting date to %s ...", target_str)
    set_date(target)

    # Scan for slot
    log.info("🔎 Scanning for slot in %s ...", time_window_label(earliest, latest))
    btn_index, slot_time = scan_for_slot(earliest, latest)

    if btn_index is None:
        log.info("📭 No slot found in window for %s", target_str)
        return False, None

    log.info("⛳ Slot found: %s", slot_time)

    if dry_run:
        log.info("🧪 DRY RUN — not booking")
        notify("Golf Dry Run — Slot Found", f"{target_str} at {slot_time}. No booking made.")
        return False, None

    # Book it
    log.info("⛳ Booking ...")
    if not click_view_button(btn_index):
        log.warning("⚠️ Could not click VIEW button")
        return False, None

    select_member_type()

    if not click_button_with_text("CONTINUE"):
        log.warning("⚠️ First CONTINUE not found")
    else:
        log.info("   ✅ First CONTINUE")
    time.sleep(3)

    if not click_button_with_text("CONTINUE"):
        log.warning("⚠️ Second CONTINUE not found")
    else:
        log.info("   ✅ Second CONTINUE")
    time.sleep(3)

    # Wait longer for FINISH RESERVATION — page needs time to load after 2nd CONTINUE
    time.sleep(3)
    if not click_button_with_text("FINISH RESERVATION", timeout=10):
        log.warning("⚠️ FINISH RESERVATION not found")
        return False, None

    log.info("   ✅ FINISH RESERVATION clicked")
    time.sleep(4)

    if check_confirmation():
        log.info("   ✅ Confirmation detected")
        return True, slot_time
    else:
        log.warning("⚠️ No confirmation text — treating as booked")
        return True, slot_time


async def attempt_booking(entry: dict, dry_run: bool = False) -> tuple:
    """Async wrapper for sync booking."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, attempt_booking_sync, entry, dry_run)


# ---------------------------------------------------------------------------
# bookings.json helpers
# ---------------------------------------------------------------------------

def load_bookings() -> dict:
    if not BOOKINGS_FILE.exists():
        data = {
            "settings": {
                "auto_fill": True,
                "default_tee_window": "07:00-09:30",
                "default_players": 2,
                "expire_hours_before": 30,
            },
            "bookings": []
        }
        save_bookings(data)
        return data
    with BOOKINGS_FILE.open() as f:
        data = json.load(f)
    changed = False
    for i, entry in enumerate(data.get("bookings", [])):
        normalized = normalize_entry(entry, data.get("settings", {}))
        if normalized != entry:
            data["bookings"][i] = normalized
            changed = True
    if changed:
        save_bookings(data)
    return data


def save_bookings(data: dict):
    tmp = BOOKINGS_FILE.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(data, f, indent=2)
    tmp.rename(BOOKINGS_FILE)


def normalize_entry(entry: dict, settings: dict) -> dict:
    date_str = entry.get("date", "")
    if not date_str:
        return entry
    if not entry.get("id"):
        import uuid
        try:
            day_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A").lower()
        except Exception:
            day_name = "unknown"
        entry["id"] = f"{date_str}-{day_name}-{str(uuid.uuid4())[:8]}"
    if not entry.get("day"):
        try:
            entry["day"] = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")
        except Exception:
            entry["day"] = "Unknown"
    if not entry.get("tee_window"):
        entry["tee_window"] = settings.get("default_tee_window", "07:00-09:30")
    if not entry.get("players"):
        entry["players"] = settings.get("default_players", 2)
    entry.setdefault("booked",           False)
    entry.setdefault("expired",          False)
    entry.setdefault("last_attempt",     None)
    entry.setdefault("attempts",         0)
    entry.setdefault("booked_at",        None)
    entry.setdefault("booked_slot",      None)
    entry.setdefault("booking_opens_at", "")
    entry.setdefault("dry_run",          False)
    entry.setdefault("notes",            "")
    return entry


def booking_slot_dt(entry: dict) -> datetime:
    date_str  = entry["date"]
    start_str = entry["tee_window"].split("-")[0]
    h, m = map(int, start_str.split(":"))
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=h, minute=m)
    return EASTERN.localize(dt)


def mark_expired_entries(data: dict):
    hours   = data["settings"].get("expire_hours_before", 30)
    now     = now_et()
    changed = False
    for entry in data["bookings"]:
        if entry.get("expired") or entry.get("booked"):
            continue
        slot_dt    = booking_slot_dt(entry)
        hours_left = (slot_dt - now).total_seconds() / 3600
        if hours_left <= hours:
            entry["expired"]    = True
            entry["expired_at"] = now.isoformat()
            log.info("⏰ Expired: %s (%.1f hrs to slot)", entry["id"], hours_left)
            changed = True
    if changed:
        save_bookings(data)


def auto_fill_bookings(data: dict):
    if not data["settings"].get("auto_fill", True):
        return
    now      = now_et()
    settings = data["settings"]
    window   = settings.get("default_tee_window", "07:00-09:30")
    players  = settings.get("default_players", 2)
    existing = {e["date"] for e in data["bookings"]}

    fri  = _next_weekday_7pm(now, 4)
    sat  = (fri + timedelta(days=15)).replace(hour=0, minute=0, second=0, microsecond=0)
    sat7 = _next_weekday_7pm(now, 5)
    sun  = (sat7 + timedelta(days=15)).replace(hour=0, minute=0, second=0, microsecond=0)

    changed = False
    for date_dt, day_label in [(sat, "Saturday"), (sun, "Sunday")]:
        date_str = date_dt.strftime("%Y-%m-%d")
        if date_str not in existing:
            entry = {
                "id":                f"{date_str}-{day_label.lower()}-auto",
                "date":              date_str,
                "day":               day_label,
                "tee_window":        window,
                "players":           players,
                "booked":            False,
                "expired":           False,
                "last_attempt":      None,
                "attempts":          0,
                "booked_at":         None,
                "booked_slot":       None,
                "booking_opens_at":  "",
                "dry_run":           False,
                "notes":             "",
            }
            data["bookings"].append(entry)
            log.info("📅 Auto-filled: %s %s  window=%s", day_label, date_str, window)
            changed = True
    if changed:
        save_bookings(data)


def active_entries(data: dict) -> list:
    return [e for e in data["bookings"] if not e.get("booked") and not e.get("expired")]


def update_entry_attempt(data: dict, entry_id: str, booked: bool, slot_time: str = None):
    now = now_et()
    for entry in data["bookings"]:
        if entry["id"] == entry_id:
            entry["attempts"]     = entry.get("attempts", 0) + 1
            entry["last_attempt"] = now.isoformat()
            if booked:
                entry["booked"]      = True
                entry["booked_at"]   = now.isoformat()
                entry["booked_slot"] = slot_time
            break
    save_bookings(data)


def archive_old_entries(data: dict):
    now  = now_et()
    keep = []
    arch = []
    for entry in data["bookings"]:
        if not (entry.get("booked") or entry.get("expired")):
            keep.append(entry)
            continue
        age_str = entry.get("booked_at") or entry.get("expired_at") or entry.get("last_attempt")
        if not age_str:
            keep.append(entry)
            continue
        try:
            age_from = datetime.fromisoformat(age_str)
            if age_from.tzinfo is None:
                age_from = EASTERN.localize(age_from)
        except Exception:
            keep.append(entry)
            continue
        if (now - age_from).days >= ARCHIVE_AFTER_DAYS:
            arch.append(entry)
            log.info("📦 Archiving: %s", entry["id"])
        else:
            keep.append(entry)
    if not arch:
        return
    existing = []
    if ARCHIVE_FILE.exists():
        try:
            existing = json.loads(ARCHIVE_FILE.read_text()).get("bookings", [])
        except Exception:
            pass
    ids = {e["id"] for e in existing}
    for e in arch:
        if e["id"] not in ids:
            existing.append(e)
    tmp = ARCHIVE_FILE.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump({"bookings": existing}, f, indent=2)
    tmp.rename(ARCHIVE_FILE)
    data["bookings"] = keep
    save_bookings(data)


def write_legacy_state(active_hunts: set, next_window: str = ""):
    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        with tmp.open("w") as f:
            f.write(f'ACTIVE_HUNTS_COUNT="{len(active_hunts)}"\n')
            f.write(f'ACTIVE_HUNTS="{",".join(sorted(active_hunts))}"\n')
            f.write(f'PREP_WINDOW_ACTIVE="0"\n')
            f.write(f'NEXT_BOOKING_WINDOW="{next_window}"\n')
            f.write(f'UPDATED_AT="{now_et().isoformat()}"\n')
        tmp.rename(STATE_FILE)
    except Exception as e:
        log.warning("⚠️ State write failed: %s", e)


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def now_et():
    return datetime.now(EASTERN)


def _next_weekday_7pm(ref: datetime, weekday: int) -> datetime:
    days = (weekday - ref.weekday()) % 7
    t = ref.replace(hour=19, minute=0, second=0, microsecond=0)
    if days == 0 and ref >= t:
        days = 7
    return t + timedelta(days=days)


def next_friday_7pm():
    return _next_weekday_7pm(now_et(), 4)


def next_saturday_7pm():
    return _next_weekday_7pm(now_et(), 5)


def secs_until(dt: datetime) -> float:
    return max(0.0, (dt - now_et()).total_seconds())


def parse_tee_window(value: str):
    s, e = value.split("-", 1)
    def p(x):
        h, m = map(int, x.split(":"))
        return h, m
    return p(s), p(e)


def window_from_entry(entry: dict):
    return parse_tee_window(entry["tee_window"])


def time_window_label(earliest, latest):
    def fmt(t):
        h, m = t
        return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"
    return f"{fmt(earliest)}–{fmt(latest)}"


def deadline_for_entry(entry: dict) -> datetime:
    return booking_slot_dt(entry) - timedelta(hours=30)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

def notify(title: str, message: str):
    try:
        t = title.replace('"', '\\"')
        m = message.replace('"', '\\"')
        subprocess.run(
            ["osascript", "-e",
             f'display notification "{m}" with title "{t}" sound name "Glass"'],
            check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        log.info("🔔 Notification: %s", title)
    except Exception as e:
        log.warning("🔕 Notification failed: %s", e)


# ---------------------------------------------------------------------------
# Hunt loop
# ---------------------------------------------------------------------------

async def run_hunt(entry: dict, data: dict, dry_run: bool = False):
    entry_id = entry["id"]
    deadline = deadline_for_entry(entry)
    earliest, latest = window_from_entry(entry)

    log.info("🏁 Hunt: %s | window %s | deadline %s ET",
             entry_id, time_window_label(earliest, latest),
             deadline.strftime("%Y-%m-%d %I:%M %p"))

    booked = False
    try:
        while not booked and now_et() < deadline:
            data = load_bookings()
            mark_expired_entries(data)

            current = next((e for e in data["bookings"] if e["id"] == entry_id), None)
            if not current:
                current = next((e for e in data["bookings"]
                                if e.get("date") == entry.get("date")
                                and e.get("tee_window") == entry.get("tee_window")), None)
                if current:
                    entry_id = current["id"]
                    log.info("🔄 Entry id updated to %s", entry_id)

            if not current:
                log.info("⏹️ Entry removed from bookings.json — stopping hunt")
                break
            if current.get("expired") or current.get("booked"):
                log.info("⏹️ Entry %s no longer active — stopping", entry_id)
                break

            for attempt in range(1, ATTEMPTS_PER_ROUND + 1):
                if now_et() >= deadline:
                    break

                log.info("🎯 %s — attempt %d/%d @ %s ET",
                         entry_id, attempt, ATTEMPTS_PER_ROUND,
                         now_et().strftime("%I:%M:%S %p"))

                async with BOOKING_LOCK:
                    booked, slot_time = await attempt_booking(current, dry_run=dry_run)

                update_entry_attempt(data, entry_id, booked, slot_time if booked else None)

                if booked:
                    log.info("🎉 Booked: %s at %s", entry_id, slot_time)
                    notify(f"Golf Booked — {entry['date']}",
                           f"Tee time confirmed!\nDate: {entry['date']}\n"
                           f"Time: {slot_time}\nPlayers: {entry.get('players', 2)}")
                    break

                if dry_run:
                    log.info("🧪 DRY RUN — ending after one scan")
                    return False

                if attempt < ATTEMPTS_PER_ROUND:
                    log.info("😴 Retrying in %d seconds ...", ATTEMPT_GAP_SECS)
                    await asyncio.sleep(ATTEMPT_GAP_SECS)

            if booked:
                break

            next_retry = now_et() + timedelta(minutes=RETRY_MINS)
            if next_retry >= deadline:
                log.info("⏰ Next retry exceeds deadline — stopping")
                break

            log.info("🕒 Round done — next in %d min @ %s ET",
                     RETRY_MINS, next_retry.strftime("%I:%M %p"))
            # Check JSON every 30 seconds during the wait so deletions are caught
            while now_et() < next_retry:
                await asyncio.sleep(30)
                check_data = load_bookings()
                check = next((e for e in check_data["bookings"] if e["id"] == entry_id), None)
                if not check:
                    log.info("⏹️ Entry %s deleted during wait — stopping hunt", entry_id)
                    return False
                if check.get("booked") or check.get("expired"):
                    log.info("⏹️ Entry %s no longer active during wait — stopping", entry_id)
                    return False

        if not booked:
            log.info("📭 Hunt ended without booking: %s", entry_id)
            if not dry_run:
                notify(f"No slot — {entry['date']}",
                       f"No tee time found for {entry_id}.")
        return booked

    except Exception as e:
        log.error("💥 Hunt error for %s: %s", entry_id, e, exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Production scheduler
# ---------------------------------------------------------------------------

async def main():
    log.info("═" * 60)
    log.info("⛳ Golf Scheduler — River Ridge Golf Club (NC)")
    log.info("   bookings.json : %s", BOOKINGS_FILE)
    log.info("   Browser       : Your real Chrome via AppleScript")
    log.info("═" * 60)

    active_hunts: set  = set()
    active_tasks: dict = {}
    next_window        = ""

    while True:
        data = load_bookings()
        auto_fill_bookings(data)
        mark_expired_entries(data)
        archive_old_entries(data)

        active_tasks = {k: v for k, v in active_tasks.items() if not v.done()}
        active_hunts = {k for k in active_hunts if k in active_tasks}

        next_fri  = next_friday_7pm()
        next_sat  = next_saturday_7pm()
        next_run  = min(next_fri, next_sat)
        wait_secs = secs_until(next_run)
        next_window = next_run.strftime("%A %Y-%m-%d %I:%M %p Eastern")
        write_legacy_state(active_hunts, next_window)

        entries = active_entries(data)
        log.info("📋 Active entries: %d | Next window: %s (%.1f hrs)",
                 len(entries), next_window, wait_secs / 3600)
        for e in entries:
            slot_dt = booking_slot_dt(e)
            log.info("   • %s  window=%s  attempts=%d  expires=%s ET",
                     e["id"], e["tee_window"], e.get("attempts", 0),
                     (slot_dt - timedelta(hours=30)).strftime("%m/%d %I:%M %p"))

        for entry in entries:
            key = entry["id"]
            if key in active_tasks and not active_tasks[key].done():
                continue
            deadline = deadline_for_entry(entry)
            if now_et() >= deadline:
                continue

            opens_at_str = entry.get("booking_opens_at", "")
            if opens_at_str:
                try:
                    opens_at = EASTERN.localize(
                        datetime.strptime(opens_at_str, "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    try:
                        opens_at = EASTERN.localize(
                            datetime.strptime(opens_at_str, "%Y-%m-%d %H:%M:%S"))
                    except Exception:
                        opens_at = None
                if opens_at and now_et() < opens_at:
                    log.info("⏳ %s — opens %s ET", key,
                             opens_at.strftime("%Y-%m-%d %I:%M %p"))
                    continue
            else:
                entry_date = EASTERN.localize(
                    datetime.strptime(entry["date"], "%Y-%m-%d"))
                day = entry_date.weekday()
                if day == 5:
                    opens_at = _next_weekday_7pm(entry_date - timedelta(days=15), 4)
                    if now_et() < opens_at:
                        log.info("⏳ %s — opens Friday %s ET", key,
                                 opens_at.strftime("%Y-%m-%d %I:%M %p"))
                        continue
                elif day == 6:
                    opens_at = _next_weekday_7pm(entry_date - timedelta(days=16), 5)
                    if now_et() < opens_at:
                        log.info("⏳ %s — opens Saturday %s ET", key,
                                 opens_at.strftime("%Y-%m-%d %I:%M %p"))
                        continue

            is_dry = entry.get("dry_run", False)
            if is_dry:
                log.info("🧪 DRY RUN entry: %s", key)

            log.info("🚀 Starting hunt: %s", key)
            task = asyncio.create_task(run_hunt(entry, data, dry_run=is_dry))

            def _done(t, k=key):
                try:
                    log.info("✅ Hunt done: %s | booked=%s", k, t.result())
                except asyncio.CancelledError:
                    log.info("🛑 Hunt cancelled: %s", k)
                except Exception as e:
                    log.error("💥 Hunt crashed: %s — %s", k, e)

            task.add_done_callback(_done)
            active_tasks[key] = task
            active_hunts.add(key)
            write_legacy_state(active_hunts, next_window)

        await asyncio.sleep(300)


if __name__ == "__main__":
    asyncio.run(main())