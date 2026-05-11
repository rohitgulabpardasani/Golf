# Golf Automation — River Ridge Golf Club

## How it works

Uses **AppleScript to control your real Chrome browser**.
No Playwright. No debug ports. No Cloudflare issues.
Your real Rohit Chrome profile is used — Cloudflare already trusts it.
If Cloudflare appears, the script clicks the checkbox automatically using
System Events (real mouse click).

## Files

| File | Purpose |
|---|---|
| `book_tee_time.py` | Scheduler — never run manually |
| `bookings.json` | Booking targets and state — **only file you edit** |
| `golf_start.sh` | launchd wrapper |
| `com.rp.golf.plist` | launchd job |
| `.env` | Your credentials (create once) |

---

## Step 1 — Remove all old stuff

```bash
# Stop all launchd jobs
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.rp.golf.plist 2>/dev/null
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.rp.chrome.plist 2>/dev/null

# Kill any running processes
pkill -f "book_tee_time" 2>/dev/null || true
pkill -f "caffeinate" 2>/dev/null || true
pkill -f "chrome_start" 2>/dev/null || true
pkill -f "remote-debugging-port" 2>/dev/null || true

# Remove old plist files
rm -f ~/Library/LaunchAgents/com.rp.golf.plist
rm -f ~/Library/LaunchAgents/com.rp.chrome.plist

# Delete Golf folder completely
rm -rf /Users/rp/scripts/Golf

# Verify nothing running
ps aux | grep -E "book_tee|golf" | grep -v grep

sleep 2
echo "All clear"
```

---

## Step 2 — Fresh setup

```bash
# Create fresh folder
mkdir -p /Users/rp/scripts/Golf

# Copy all 5 files into the folder:
# book_tee_time.py, bookings.json, golf_start.sh, com.rp.golf.plist, README.md
```

---

## Step 3 — Create .env

```bash
nano /Users/rp/scripts/Golf/.env
```

Add:
```
GOLF_USERNAME=your_ezlinks_email
GOLF_PASSWORD=your_ezlinks_password
```
Save: Ctrl+O, Enter, Ctrl+X

---

## Step 4 — Install package

```bash
/Users/rp/scripts/venv/bin/pip install pytz
```

---

## Step 5 — Make executable and verify

```bash
chmod +x /Users/rp/scripts/Golf/golf_start.sh
/Users/rp/scripts/venv/bin/python3 -m py_compile /Users/rp/scripts/Golf/book_tee_time.py && echo OK
```

---

## Step 6 — Grant permissions (one-time)

**System Settings → Privacy & Security → Automation**
- Terminal → Google Chrome ✅

**System Settings → Privacy & Security → Accessibility**
- Terminal ✅

These allow AppleScript to control Chrome and click the Cloudflare checkbox.

---

## Step 7 — Install and start

```bash
cp /Users/rp/scripts/Golf/com.rp.golf.plist ~/Library/LaunchAgents/

launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.rp.golf.plist
launchctl kickstart -k gui/$(id -u)/com.rp.golf

tail -f /Users/rp/scripts/Golf/golf_scheduler.log
```

---

## Daily use

Nothing to do. When booking time arrives:
1. Scheduler opens Chrome automatically
2. Navigates to EZLinks
3. Logs in with your .env credentials
4. If Cloudflare appears — clicks the checkbox automatically
5. Finds a slot and books it
6. Sends you a Mac notification

---

## bookings.json — only file you ever edit

Saturday and Sunday are auto-filled every week. For anything else add a
minimal entry and save — scheduler picks it up within 5 minutes.

**Start hunting now (default 7:00–9:30 AM window):**
```json
{ "date": "2026-05-25" }
```

**Custom tee window:**
```json
{ "date": "2026-05-25", "tee_window": "13:00-13:30" }
```

**Wait for booking window to open:**
```json
{
  "date": "2026-05-26",
  "booking_opens_at": "2026-05-23T19:00:00"
}
```

**Dry run (finds slot, stops before booking):**
```json
{
  "date": "2026-05-25",
  "tee_window": "13:00-13:30",
  "dry_run": true
}
```

Only `date` is required. Everything else is auto-filled including the id.

## Deleting an entry mid-hunt
Delete from bookings.json and save — scheduler stops within 30 seconds.

## Auto-archive
Booked/expired entries move to bookings_archive.json after 7 days.
bookings.json stays small and clean.

## Watch logs
```bash
tail -f /Users/rp/scripts/Golf/golf_scheduler.log
```

## Restart after changes
```bash
launchctl kickstart -k gui/$(id -u)/com.rp.golf
```
