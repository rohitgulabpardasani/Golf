#!/usr/bin/env python3
"""
Manage bookings — view and remove entries from bookings.json
Run: python3 manage_bookings.py
"""

import json
from datetime import datetime
from pathlib import Path

import pytz

SCRIPT_DIR    = Path(__file__).resolve().parent
BOOKINGS_FILE = SCRIPT_DIR / "bookings.json"
EASTERN       = pytz.timezone("America/New_York")


def load_bookings() -> dict:
    if not BOOKINGS_FILE.exists():
        print("❌ bookings.json not found")
        raise SystemExit(1)
    with BOOKINGS_FILE.open() as f:
        return json.load(f)


def save_bookings(data: dict):
    tmp = BOOKINGS_FILE.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(data, f, indent=2)
    tmp.rename(BOOKINGS_FILE)


def status_icon(entry: dict) -> str:
    if entry.get("booked"):
        return "✅"
    if entry.get("expired"):
        return "⏰"
    if entry.get("dry_run"):
        return "🧪"
    return "🔍"


def format_entry(i: int, entry: dict) -> str:
    icon     = status_icon(entry)
    date     = entry.get("date", "?")
    day      = entry.get("day", "?")
    window   = entry.get("tee_window", "?")
    players  = entry.get("players", 2)
    attempts = entry.get("attempts", 0)
    slot     = entry.get("booked_slot", "")
    dry      = " [DRY RUN]" if entry.get("dry_run") else ""
    expired  = " [EXPIRED]" if entry.get("expired") else ""
    booked   = f" → booked {slot}" if entry.get("booked") and slot else ""

    return (
        f"  {i}. {icon} {date} ({day})"
        f"\n       Window: {window} | Players: {players} | Attempts: {attempts}"
        f"{dry}{expired}{booked}"
    )


def main():
    while True:
        data     = load_bookings()
        bookings = data.get("bookings", [])

        print()
        print("━" * 52)
        print("  ⛳  Golf Bookings Manager")
        print("━" * 52)

        if not bookings:
            print("  No bookings found.")
            print()
            return

        # Group by status
        active   = [(i, e) for i, e in enumerate(bookings) if not e.get("booked") and not e.get("expired")]
        booked   = [(i, e) for i, e in enumerate(bookings) if e.get("booked")]
        expired  = [(i, e) for i, e in enumerate(bookings) if e.get("expired") and not e.get("booked")]

        display_order = []  # (display_num, original_index, entry)
        num = 1

        if active:
            print("\n  🔍 Active (being hunted):")
            for orig_i, e in active:
                print(format_entry(num, e))
                display_order.append((num, orig_i, e))
                num += 1

        if booked:
            print("\n  ✅ Booked:")
            for orig_i, e in booked:
                print(format_entry(num, e))
                display_order.append((num, orig_i, e))
                num += 1

        if expired:
            print("\n  ⏰ Expired:")
            for orig_i, e in expired:
                print(format_entry(num, e))
                display_order.append((num, orig_i, e))
                num += 1

        print()
        print("━" * 52)
        print("  Enter number to remove, 'a' to remove all expired,")
        print("  or press Enter to quit.")
        print()

        choice = input("  Choice: ").strip().lower()

        if not choice:
            print("\n  👋 Done.\n")
            break

        if choice == "a":
            before = len(bookings)
            data["bookings"] = [e for e in bookings if not e.get("expired")]
            removed = before - len(data["bookings"])
            if removed:
                save_bookings(data)
                print(f"\n  ✅ Removed {removed} expired entries.\n")
            else:
                print("\n  Nothing to remove.\n")
            continue

        try:
            num_choice = int(choice)
            match = next((x for x in display_order if x[0] == num_choice), None)
            if not match:
                print(f"\n  ⚠️  Invalid number: {num_choice}\n")
                continue

            _, orig_i, entry = match
            print(f"\n  Remove: {entry['date']} ({entry['day']}) {entry['tee_window']}?")
            confirm = input("  Confirm? [y/N]: ").strip().lower()
            if confirm == "y":
                data["bookings"].pop(orig_i)
                save_bookings(data)
                print(f"  ✅ Removed.\n")
            else:
                print("  Cancelled.\n")

        except ValueError:
            print(f"\n  ⚠️  Enter a number, 'a', or press Enter to quit.\n")


if __name__ == "__main__":
    main()
