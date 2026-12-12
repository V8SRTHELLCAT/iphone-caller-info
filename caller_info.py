#!/usr/bin/env python3
"""Caller info for iPhone calls on a Mac.

  python caller_info.py watch          # watch for incoming calls, pop up info
  python caller_info.py lookup NUMBER  # look up one number by hand
  python caller_info.py recent [N]     # look up your last N incoming calls

Incoming iPhone calls reach the Mac through Continuity ("Calls from iPhone"),
and macOS records them in its call history database. This program reads that
database (read-only) and looks up each new incoming number.
"""

import argparse
import csv
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone as tz

from lookup import default_region, is_hidden, lookup, risk_summary

DB_PATH = os.path.expanduser(
    os.environ.get("CALL_DB", "~/Library/Application Support/CallHistoryDB/CallHistory.storedata")
)
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "call_log.csv")
APPLE_EPOCH = 978307200  # 2001-01-01, the zero point of Apple's timestamps

BOLD, DIM, RED, YELLOW, GREEN, CYAN, RESET = (
    ("\033[1m", "\033[2m", "\033[31m", "\033[33m", "\033[32m", "\033[36m", "\033[0m")
    if sys.stdout.isatty() else ("",) * 7
)


# ---------- call history ----------

def _query(sql, args=()):
    """Read the call history, copying it first if macOS has it locked."""
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        if "unable to open" in str(e) or "authorization" in str(e):
            raise
        with tempfile.TemporaryDirectory() as tmp:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(DB_PATH + suffix):
                    shutil.copy2(DB_PATH + suffix, os.path.join(tmp, "db" + suffix))
            con = sqlite3.connect(os.path.join(tmp, "db"))
            try:
                return con.execute(sql, args).fetchall()
            finally:
                con.close()


CALL_SQL = """
    SELECT Z_PK, ZADDRESS, ZDATE, ZDURATION, ZANSWERED, ZNAME
    FROM ZCALLRECORD
    WHERE ZORIGINATED = 0 {extra}
    ORDER BY Z_PK {order}
"""


def calls_after(pk):
    return _query(CALL_SQL.format(extra="AND Z_PK > ?", order="ASC"), (pk,))


def last_calls(n):
    return list(reversed(_query(CALL_SQL.format(extra="", order="DESC") + " LIMIT ?", (n,))))


def latest_pk():
    row = _query("SELECT MAX(Z_PK) FROM ZCALLRECORD")
    return row[0][0] or 0


def check_access():
    if not os.path.exists(DB_PATH):
        sys.exit(
            "No call history found on this Mac.\n"
            "Turn on 'Calls from iPhone' in FaceTime > Settings, and on the iPhone:\n"
            "Settings > Phone > Calls on Other Devices > allow this Mac."
        )
    try:
        latest_pk()
    except sqlite3.OperationalError:
        sys.exit(
            "macOS is blocking access to the call history.\n"
            "Open System Settings > Privacy & Security > Full Disk Access,\n"
            "turn it on for the app you're running this from (Terminal, iTerm, ...),\n"
            "then quit and reopen that app and try again."
        )


# ---------- output ----------

def notify(title, subtitle, message):
    script = (
        "on run argv\n"
        "display notification (item 3 of argv) with title (item 1 of argv) "
        "subtitle (item 2 of argv) sound name \"Ping\"\n"
        "end run"
    )
    subprocess.run(["osascript", "-e", script, title, subtitle, message], capture_output=True)


def print_info(info, when=None, contact=None, answered=None):
    print(f"\n{BOLD}{'━' * 56}{RESET}")
    if when:
        status = "" if answered is None else (" (answered)" if answered else " (missed)")
        print(f"{DIM}Call at {when:%Y-%m-%d %H:%M:%S}{status}{RESET}")
    if "error" in info:
        print(f"{BOLD}{info['input']}{RESET}  {RED}{info['error']}{RESET}")
        return
    print(f"{BOLD}{CYAN}{info['international']}{RESET}" + (f"  {GREEN}(contact: {contact}){RESET}" if contact else ""))
    rows = [
        ("Country", info["country"] + (f"  {YELLOW}(foreign number){RESET}" if info["foreign"] else "")),
        ("City / region", info["city_or_region"] or "—"),
        ("Line type", info["line_type"]),
        ("Carrier", (info["carrier"] + f" {DIM}(original; may have been moved){RESET}") if info["carrier"] else "—"),
        ("Time zone", ", ".join(info["timezones"]) or "—"),
        ("Valid number", "yes" if info["valid"] else f"{RED}no — possibly spoofed{RESET}"),
    ]
    for k, v in rows:
        print(f"  {k:<14} {v}")

    if "reports" in info:
        print(f"\n  {BOLD}Online reports{RESET}")
        for r in info["reports"]:
            name = {"tellows": "Tellows", "shouldianswer": "ShouldIAnswer", "ipqualityscore": "IPQualityScore"}[r["source"]]
            if "error" in r:
                print(f"  {name:<14} {DIM}{r['error']}{RESET}")
            elif r["source"] == "tellows":
                c = RED if r["score"] >= 7 else GREEN if r["score"] <= 3 else YELLOW
                if r["ratings"]:
                    print(f"  {name:<14} {c}{r['score']}/9 {r['verdict']}{RESET} ({r['ratings']} ratings)")
                else:
                    print(f"  {name:<14} no reports yet")
            elif r["source"] == "shouldianswer":
                print(f"  {name:<14} {r['reviews']} reviews, {r['verdict']}")
            elif r["source"] == "ipqualityscore":
                flags = [k for k in ("recent_abuse", "spammer", "voip", "prepaid") if r.get(k)]
                c = RED if (r["fraud_score"] or 0) >= 75 else YELLOW if (r["fraud_score"] or 0) >= 40 else GREEN
                print(f"  {name:<14} {c}fraud score {r['fraud_score']}/100{RESET}"
                      + (f" — flags: {', '.join(flags)}" if flags else "")
                      + ("" if r.get("active") is not False else " — number inactive"))
        print(f"\n  {BOLD}Check yourself{RESET}")
        for k, url in info["links"].items():
            print(f"  {k:<14} {DIM}{url}{RESET}")


def log_call(when, raw, info, answered):
    new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "number", "country", "city_or_region", "line_type", "answered", "reports"])
        w.writerow([
            when.isoformat(timespec="seconds"),
            "HIDDEN" if info is None else info.get("e164", raw),
            "" if info is None else info.get("country", ""),
            "" if info is None else (info.get("city_or_region") or ""),
            "" if info is None else info.get("line_type", ""),
            answered,
            "" if info is None else risk_summary(info),
        ])


def handle_call(row, region, popup=True, log=True):
    _pk, raw, zdate, _dur, answered, contact = row
    when = datetime.fromtimestamp((zdate or 0) + APPLE_EPOCH, tz.utc).astimezone()
    answered = bool(answered)

    if is_hidden(raw):
        print(f"\n{BOLD}{'━' * 56}{RESET}\n{DIM}Call at {when:%Y-%m-%d %H:%M:%S}{RESET}")
        print(f"{BOLD}{YELLOW}No Caller ID{RESET} — the caller hid their number, so there's nothing to look up.")
        if popup:
            notify("📞 No Caller ID", "Hidden number", "The caller withheld their number. Logged.")
        if log:
            log_call(when, raw, None, answered)
        return

    info = lookup(raw, region)
    print_info(info, when, contact, answered)
    if popup and "error" not in info:
        where = ", ".join(x for x in (info["city_or_region"], info["country"]) if x)
        title = f"📞 {contact or info['international']}"
        notify(title, f"{where} · {info['line_type']}", risk_summary(info))
    if log:
        log_call(when, raw, info, answered)


# ---------- commands ----------

def cmd_watch(args):
    check_access()
    region = args.region or default_region()
    last = latest_pk()
    print(f"{BOLD}Watching for incoming iPhone calls…{RESET} (home country: {region}, Ctrl+C to stop)")
    print(f"{DIM}Info appears as soon as macOS logs the call, usually when it stops ringing or ends.{RESET}")
    while True:
        try:
            for row in calls_after(last):
                last = max(last, row[0])
                handle_call(row, region, popup=not args.no_popup)
        except sqlite3.Error as e:
            print(f"{DIM}(couldn't read call history this time: {e}){RESET}")
        except KeyboardInterrupt:
            break
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            break
    print("\nStopped.")


def cmd_lookup(args):
    region = args.region or default_region()
    raw = " ".join(args.number)
    if is_hidden(raw):
        sys.exit("That doesn't look like a phone number.")
    print_info(lookup(raw, region, online=not args.offline))


def cmd_recent(args):
    check_access()
    region = args.region or default_region()
    for row in last_calls(args.count):
        handle_call(row, region, popup=False, log=False)


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--region", help="your home country code, e.g. PL or US (auto-detected)")
    p = argparse.ArgumentParser(description="Show info about who's calling your iPhone.")
    sub = p.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("watch", parents=[common], help="watch for incoming calls")
    w.add_argument("--interval", type=float, default=1.5, help="seconds between checks")
    w.add_argument("--no-popup", action="store_true", help="terminal only, no macOS notification")
    w.set_defaults(func=cmd_watch)

    l = sub.add_parser("lookup", parents=[common], help="look up a number")
    l.add_argument("number", nargs="+")
    l.add_argument("--offline", action="store_true", help="skip the online report check")
    l.set_defaults(func=cmd_lookup)

    r = sub.add_parser("recent", parents=[common], help="look up your last incoming calls")
    r.add_argument("count", nargs="?", type=int, default=5)
    r.set_defaults(func=cmd_recent)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
