# Golf Automation Clean Setup

## Files

- `book_tee_time.py` — scheduler/booking brain
- `chrome_start.sh` — production Chrome guardian, port 9222
- `golf_start.sh` — launchd wrapper for scheduler
- `com.rpardasani.golf.plist` — launchd job for scheduler
- `com.rpardasani.chrome.plist` — launchd job for Chrome guardian
- `.env.template` — credentials template

## First-time setup from blank folder

```bash
mkdir -p /Users/rpardasani/scripts/Golf
cd /Users/rpardasani/scripts/Golf

# Copy all files from this ZIP into this folder first.
cp .env.template .env
nano .env
```

Create venv if needed:

```bash
python3 -m venv /Users/rpardasani/scripts/venv
/Users/rpardasani/scripts/venv/bin/pip install playwright pytz requests
/Users/rpardasani/scripts/venv/bin/python -m playwright install chromium
```

Make scripts executable and verify:

```bash
chmod +x chrome_start.sh golf_start.sh book_tee_time.py
python3 -m py_compile book_tee_time.py
```

Install launchd jobs:

```bash
cp com.rpardasani.golf.plist ~/Library/LaunchAgents/
cp com.rpardasani.chrome.plist ~/Library/LaunchAgents/

launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.rpardasani.golf.plist 2>/dev/null
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.rpardasani.chrome.plist 2>/dev/null

launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.rpardasani.golf.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.rpardasani.chrome.plist

launchctl kickstart -k gui/$(id -u)/com.rpardasani.golf
launchctl kickstart -k gui/$(id -u)/com.rpardasani.chrome
```

Watch logs:

```bash
tail -f golf_scheduler.log
```

## Production behavior

- 8-minute prep window
- Chrome opens when `PREP_WINDOW_ACTIVE=1`
- Date flip refresh/login happens during prep
- Booking starts Friday/Saturday 7 PM
- 5 attempts, 30 seconds apart
- then waits 60 minutes and repeats until deadline
- Chrome stays open while any hunt is active
- Chrome closes when no prep and no active hunts

## Preferred manual CLI

Full realistic isolated test:

```bash
python3 book_tee_time.py --booking-date 2026-05-16 --tee-window 15:00-15:30 --run-at 09:59 --isolated --prep
```

This means:
- target date: 2026-05-16
- tee slot search: 3:00–3:30 PM
- prep starts 8 minutes before 09:59
- booking starts at 09:59
- use isolated Chrome on port 9223
- no state file impact

Custom prep minutes:

```bash
python3 book_tee_time.py --booking-date 2026-05-16 --tee-window 15:00-15:30 --run-at 09:59 --isolated --prep 5
```

Run immediately without prep:

```bash
python3 book_tee_time.py --booking-date 2026-05-16 --tee-window 15:00-15:30 --isolated
```

Dry run:

```bash
python3 book_tee_time.py --booking-date 2026-05-16 --tee-window 15:00-15:30 --run-at 09:59 --dry-run --prep
```

## State file

`golf_state.env` is generated automatically. Important fields:

```bash
ACTIVE_HUNTS_COUNT="0"
PREP_WINDOW_ACTIVE="0"
BOTH_BOOKED="0"
CURRENT_PAIR_BOOKED="0"
```

Chrome opens only if:
- `PREP_WINDOW_ACTIVE=1`, or
- `ACTIVE_HUNTS_COUNT > 0`.

Chrome no longer opens merely because `BOTH_BOOKED=0`.

Isolated and dry-run modes use port 9223 and `ChromeProfile_Isolated` and do not touch state.
