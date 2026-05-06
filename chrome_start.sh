#!/bin/bash

SCRIPT_DIR="/Users/rpardasani/scripts/Golf"
LOG="$SCRIPT_DIR/golf_scheduler.log"
STATE="$SCRIPT_DIR/golf_state.env"
HOLD="$SCRIPT_DIR/manual_chrome_hold.flag"
LOGIN_URL="https://rridgencmem.ezlinksgolf.com/index.html#!/login"

# How long to keep Chrome alive after prep/hunt/manual run finishes.
# This avoids instant close/reopen churn but does NOT keep Chrome forever.
IDLE_GRACE_SECS=900   # 15 minutes

cd "$SCRIPT_DIR" || exit 1

echo "$(date): 🌐 Chrome guardian started (state-driven with idle grace)" >> "$LOG"

LAST_STATE=""
LAST_NEEDED_TS=0

hide_chrome_background() {
  /usr/bin/osascript -e 'tell application "Google Chrome" to set visible to false' >/dev/null 2>&1
}

open_automation_chrome() {
  echo "$(date): 🌐 Opening hidden automation Chrome with persistent ChromeProfile" >> "$LOG"

  /Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
    --remote-debugging-port=9222 \
    --user-data-dir="$SCRIPT_DIR/ChromeProfile" \
    --no-first-run \
    --no-default-browser-check \
    "$LOGIN_URL" >/dev/null 2>&1 &

  sleep 5
  hide_chrome_background
}

while true; do
  NOW_TS=$(date +%s)

  if [ ! -f "$STATE" ]; then
    {
      echo 'ACTIVE_SATURDAY=""'
      echo 'ACTIVE_SUNDAY=""'
      echo 'BOOKED_SATURDAY=""'
      echo 'BOOKED_SUNDAY=""'
      echo 'BOOKED_TARGETS=""'
      echo 'ACTIVE_HUNTS=""'
      echo 'ACTIVE_HUNTS_COUNT="0"'
      echo 'CURRENT_PAIR_BOOKED="0"'
      echo 'BOTH_BOOKED="1"'
      echo 'PREP_WINDOW_ACTIVE="0"'
      echo 'NEXT_BOOKING_WINDOW=""'
    } > "$STATE"
  fi

  source "$STATE"

  SHOULD_OPEN=0

  # Open/keep Chrome during automated prep.
  if [ "${PREP_WINDOW_ACTIVE:-0}" = "1" ]; then
    SHOULD_OPEN=1
  fi

  # Keep Chrome while any automated hunt is active.
  if [ "${ACTIVE_HUNTS_COUNT:-0}" != "0" ]; then
    SHOULD_OPEN=1
  fi

  # Keep Chrome while manual isolated run is active.
  if [ -f "$HOLD" ]; then
    SHOULD_OPEN=1
  fi

  if [ "$SHOULD_OPEN" = "1" ]; then
    LAST_NEEDED_TS=$NOW_TS

    if ! lsof -iTCP:9222 -sTCP:LISTEN >/dev/null 2>&1; then
      open_automation_chrome
      LAST_STATE="OPENED"
    else
      if curl -s "http://localhost:9222/json/list" | grep -q "ezlinksgolf"; then
        if [ "$LAST_STATE" != "RUNNING_WITH_GOLF_TAB" ]; then
          echo "$(date): 🌐 Automation Chrome running with golf tab" >> "$LOG"
          LAST_STATE="RUNNING_WITH_GOLF_TAB"
        fi
        hide_chrome_background
      else
        if [ "$LAST_STATE" != "REOPENING_GOLF_TAB" ]; then
          echo "$(date): 🌐 Chrome alive but golf tab missing — opening hidden golf tab" >> "$LOG"
          LAST_STATE="REOPENING_GOLF_TAB"
        fi

        /Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
          --remote-debugging-port=9222 \
          --user-data-dir="$SCRIPT_DIR/ChromeProfile" \
          --no-first-run \
          --no-default-browser-check \
          "$LOGIN_URL" >/dev/null 2>&1 &

        sleep 3
        hide_chrome_background
      fi
    fi

  else
    IDLE_FOR=$((NOW_TS - LAST_NEEDED_TS))

    if lsof -iTCP:9222 -sTCP:LISTEN >/dev/null 2>&1; then
      if [ "$LAST_NEEDED_TS" = "0" ]; then
        LAST_NEEDED_TS=$NOW_TS
        IDLE_FOR=0
      fi

      if [ "$IDLE_FOR" -ge "$IDLE_GRACE_SECS" ]; then
        if [ "$LAST_STATE" != "CLOSING_AFTER_GRACE" ]; then
          echo "$(date): 🧹 No prep, no active hunts, no manual hold for ${IDLE_GRACE_SECS}s — closing automation Chrome" >> "$LOG"
          LAST_STATE="CLOSING_AFTER_GRACE"
        fi
        pkill -f "$SCRIPT_DIR/ChromeProfile"
      else
        if [ "$LAST_STATE" != "IDLE_GRACE" ]; then
          echo "$(date): 💤 Chrome idle grace active — will close after ${IDLE_GRACE_SECS}s if still unused" >> "$LOG"
          LAST_STATE="IDLE_GRACE"
        fi
        hide_chrome_background
      fi
    else
      if [ "$LAST_STATE" != "CLOSED" ]; then
        echo "$(date): 💤 Chrome closed — waiting for prep/manual/active hunt" >> "$LOG"
        LAST_STATE="CLOSED"
      fi
    fi
  fi

  sleep 30
done
