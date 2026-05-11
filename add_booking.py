#!/usr/bin/env python3
"""
Add a booking entry interactively.
Run: python3 add_booking.py
"""

import json
import uuid
from datetime import datetime
from pathlib import Path

import pytz

SCRIPT_DIR    = Path(__file__).resolve().parent
BOOKINGS_FILE = SCRIPT_DIR / "bookings.json"
EASTERN       = pytz.timezone("America/New_York")


def load_bookings() -> dict:
    if not BOOKINGS_FILE.exists():
        return {
            "settings": {
                "auto_fill": True,
                "default_tee_window": "07:00-09:30",
                "default_players": 2,
                "expire_hours_before": 30,
            },
            "bookings": []
        }
    with BOOKINGS_FILE.open() as f:
        return json.load(f)


def save_bookings(data: dict):
    tmp = BOOKINGS_FILE.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(data, f, indent=2)
    tmp.rename(BOOKINGS_FILE)


def ask(prompt: str, default: str = None, required: bool = False) -> str:
    if default:
        full_prompt = f"  {prompt} [{default}]: "
    else:
        full_prompt = f"  {prompt}: "

    while True:
        val = input(full_prompt).strip()
        if not val and default:
            return default
        if not val and required:
            print(f"  ⚠️  This field is required.")
            continue
        if not val and not required:
            return ""
        return val


def ask_bool(prompt: str, default: bool = False) -> bool:
    default_str = "Y/n" if default else "y/N"
    val = input(f"  {prompt} [{default_str}]: ").strip().lower()
    if not val:
        return default
    return val in ("y", "yes")


def validate_date(val: str) -> bool:
    try:
        datetime.strptime(val, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def validate_tee_window(val: str) -> bool:
    try:
        if "-" not in val:
            return False
        s, e = val.split("-", 1)
        for part in [s, e]:
            h, m = map(int, part.split(":"))
            if not (0 <= h <= 23 and 0 <= m <= 59):
                return False
        return True
    except Exception:
        return False


def validate_datetime(val: str) -> bool:
    try:
        datetime.strptime(val, "%Y-%m-%dT%H:%M:%S")
        return True
    except ValueError:
        return False


def main():
    print()
    print("━" * 50)
    print("  ⛳  Add Golf Booking")
    print("━" * 50)
    print("  Press Enter to accept defaults shown in [brackets].")
    print("  Fields marked * are required.")
    print()

    data     = load_bookings()
    settings = data.get("settings", {})
    default_window  = settings.get("default_tee_window", "07:00-09:30")
    default_players = str(settings.get("default_players", 2))

    # --- Date (required) ---
    print("* Booking date")
    while True:
        date_str = ask("Date (YYYY-MM-DD)", required=True)
        if validate_date(date_str):
            break
        print("  ⚠️  Invalid date. Use format YYYY-MM-DD e.g. 2026-05-25")

    dt       = datetime.strptime(date_str, "%Y-%m-%d")
    day_name = dt.strftime("%A")
    print(f"  → {day_name}")
    print()

    # --- Tee window ---
    print(f"  Tee time window (HH:MM-HH:MM, 24-hour)")
    while True:
        window = ask("Window", default=default_window)
        if not window:
            window = default_window
        if validate_tee_window(window):
            break
        print("  ⚠️  Invalid window. Use format HH:MM-HH:MM e.g. 07:00-09:30")
    print()

    # --- Players ---
    print("  Number of players")
    while True:
        players_str = ask("Players", default=default_players)
        if not players_str:
            players_str = default_players
        try:
            players = int(players_str)
            if 1 <= players <= 4:
                break
            print("  ⚠️  Players must be between 1 and 4")
        except ValueError:
            print("  ⚠️  Enter a number")
    print()

    # --- Booking opens at ---
    print("  When should hunting start?")
    print("  Leave blank for:")
    print("    Saturday → auto starts Friday 7 PM ET")
    print("    Sunday   → auto starts Saturday 7 PM ET")
    print("    Any other day → starts immediately")
    print("  Or enter a specific datetime e.g. 2026-05-23T19:00:00 (Eastern)")

    booking_opens_at = ""
    while True:
        val = ask("Booking opens at (YYYY-MM-DDTHH:MM:SS)", default="")
        if not val:
            booking_opens_at = ""
            break
        if validate_datetime(val):
            booking_opens_at = val
            break
        print("  ⚠️  Use format YYYY-MM-DDTHH:MM:SS e.g. 2026-05-23T19:00:00")
    print()

    # --- Dry run ---
    print("  Dry run = find a slot but stop before booking")
    dry_run = ask_bool("Dry run?", default=False)
    print()

    # --- Notes ---
    notes = ask("Notes (optional)", default="")
    print()

    # --- Build entry ---
    entry_id = f"{date_str}-{day_name.lower()}-{str(uuid.uuid4())[:8]}"

    entry = {
        "id":                entry_id,
        "date":              date_str,
        "day":               day_name,
        "tee_window":        window,
        "players":           players,
        "booked":            False,
        "expired":           False,
        "last_attempt":      None,
        "attempts":          0,
        "booked_at":         None,
        "booked_slot":       None,
        "booking_opens_at":  booking_opens_at,
        "dry_run":           dry_run,
        "notes":             notes,
    }

    # --- Preview ---
    print("━" * 50)
    print("  Preview:")
    print(f"    Date          : {date_str} ({day_name})")
    print(f"    Tee window    : {window}")
    print(f"    Players       : {players}")
    print(f"    Opens at      : {booking_opens_at or 'auto'}")
    print(f"    Dry run       : {'Yes' if dry_run else 'No'}")
    if notes:
        print(f"    Notes         : {notes}")
    print()

    confirm = ask_bool("Add this booking?", default=True)
    if not confirm:
        print("\n  ❌ Cancelled — nothing saved.\n")
        return

    # --- Save ---
    data["bookings"].append(entry)
    save_bookings(data)

    print()
    print("━" * 50)
    print(f"  ✅ Booking added: {entry_id}")
    print(f"  Scheduler picks it up within 5 minutes.")
    print("━" * 50)
    print()


if __name__ == "__main__":
    main()
