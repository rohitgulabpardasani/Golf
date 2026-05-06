#!/bin/bash
SCRIPT_DIR="/Users/rpardasani/scripts/Golf"
VENV="/Users/rpardasani/scripts/venv/bin/python3"
LOG="$SCRIPT_DIR/golf_scheduler.log"

echo "$(date): Starting golf scheduler" >> "$LOG"

if [ -f "$SCRIPT_DIR/.env" ]; then
  set -a
  source "$SCRIPT_DIR/.env"
  set +a
fi

cd "$SCRIPT_DIR" || exit 1
exec caffeinate -i "$VENV" -u book_tee_time.py >> "$LOG" 2>&1
