#!/usr/bin/env python3
"""Collect posted ride wait times for Universal Orlando parks.

Data source: the free Real Time API at Queue-Times.com (Powered by Queue-Times.com,
https://queue-times.com/). Their data refreshes about every 5 minutes.

Uses only the Python standard library (3.9+). Examples:

    python collect_waits.py --db waits.db                 # one snapshot into SQLite
    python collect_waits.py --csv-dir data                # one snapshot into data/YYYY-MM-DD.csv
    python collect_waits.py --load-csv data --db waits.db # build/refresh SQLite from the CSVs
    python collect_waits.py --parks 65 64 334 --db waits.db

Park ids (from https://queue-times.com/parks.json, checked Dec 2026):
    65  = Universal Studios Florida   64 = Islands of Adventure
    334 = Epic Universe               67 = Volcano Bay
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://queue-times.com/parks/{park_id}/queue_times.json"
USER_AGENT = "wait-time-portfolio-project/1.0 (personal, non-commercial)"
PARK_NAMES = {
    65: "Universal Studios Florida",
    64: "Islands of Adventure",
    334: "Epic Universe",
    67: "Volcano Bay",
}
DEFAULT_PARKS = [65]
MAX_PLAUSIBLE_WAIT = 300   # minutes; anything above is treated as a placeholder
STALE_AFTER_MIN = 60       # an "open" reading older than this is not trusted

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/New_York")
except Exception:  # e.g. Windows without the tzdata package
    LOCAL_TZ = None

COLUMNS = [
    "fetched_at_utc", "fetched_at_local", "park_id", "park_name", "land_name",
    "ride_id", "ride_name", "is_open", "posted_wait", "raw_wait", "status",
    "last_updated_utc",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS waits (
    fetched_at_utc   TEXT    NOT NULL,  -- when this script asked (UTC, ISO 8601)
    fetched_at_local TEXT,              -- same moment in Orlando time
    park_id          INTEGER NOT NULL,
    park_name        TEXT,
    land_name        TEXT,
    ride_id          INTEGER NOT NULL,
    ride_name        TEXT,
    is_open          INTEGER NOT NULL,  -- 1 open, 0 closed
    posted_wait      INTEGER,           -- minutes; NULL unless status = 'open'
    raw_wait         INTEGER,           -- value exactly as the API gave it
    status           TEXT    NOT NULL,  -- open | closed | suspect | stale
    last_updated_utc TEXT    NOT NULL,  -- when Queue-Times last refreshed the ride
    PRIMARY KEY (ride_id, last_updated_utc)  -- same reading is never stored twice
);
CREATE INDEX IF NOT EXISTS idx_waits_park_time ON waits (park_id, last_updated_utc);
"""


def parse_ts(value: str) -> datetime:
    """Parse '2026-12-11T14:21:25.000Z' into an aware UTC datetime."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_local(dt: datetime) -> str | None:
    return dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S") if LOCAL_TZ else None


def fetch_park(park_id: int, tries: int = 3, timeout: int = 20) -> dict:
    """Download one park's current queue times, retrying on network hiccups."""
    url = API_URL.format(park_id=park_id)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_err = None
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            last_err = err
            if attempt < tries:
                time.sleep(5 * attempt)
    raise RuntimeError(f"park {park_id}: {last_err}")


def classify(ride: dict, fetched_at: datetime) -> tuple[str, int | None]:
    """Return (status, clean posted wait) for one ride reading."""
    raw = ride.get("wait_time")
    if not ride.get("is_open"):
        return "closed", None          # closed rides report 0, which is not a wait
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0 or raw > MAX_PLAUSIBLE_WAIT:
        return "suspect", None
    age_min = (fetched_at - parse_ts(ride["last_updated"])).total_seconds() / 60
    if age_min > STALE_AFTER_MIN:
        return "stale", None
    return "open", raw


def to_rows(park_id: int, payload: dict, fetched_at: datetime) -> list[dict]:
    """Flatten the API's lands -> rides structure into one row per ride."""
    groups = [(land.get("name"), land.get("rides", [])) for land in payload.get("lands", [])]
    groups.append((None, payload.get("rides", [])))  # rides not assigned to a land
    rows = []
    for land_name, rides in groups:
        for ride in rides:
            if "id" not in ride or "last_updated" not in ride:
                continue
            status, wait = classify(ride, fetched_at)
            raw = ride.get("wait_time")
            rows.append({
                "fetched_at_utc": iso_utc(fetched_at),
                "fetched_at_local": iso_local(fetched_at),
                "park_id": park_id,
                "park_name": PARK_NAMES.get(park_id, f"park {park_id}"),
                "land_name": land_name,
                "ride_id": ride["id"],
                "ride_name": ride.get("name"),
                "is_open": 1 if ride.get("is_open") else 0,
                "posted_wait": wait,
                "raw_wait": raw if isinstance(raw, int) and not isinstance(raw, bool) else None,
                "status": status,
                "last_updated_utc": iso_utc(parse_ts(ride["last_updated"])),
            })
    return rows


def save_sqlite(rows: list[dict], db_path: Path) -> int:
    con = sqlite3.connect(db_path)
    try:
        con.executescript(SCHEMA)
        before = con.total_changes
        con.executemany(
            f"INSERT OR IGNORE INTO waits ({','.join(COLUMNS)}) "
            f"VALUES ({','.join(':' + c for c in COLUMNS)})",
            rows,
        )
        con.commit()
        return con.total_changes - before
    finally:
        con.close()


def save_csv(rows: list[dict], csv_dir: Path, fetched_at: datetime) -> int:
    csv_dir.mkdir(parents=True, exist_ok=True)
    day = (fetched_at.astimezone(LOCAL_TZ) if LOCAL_TZ else fetched_at).strftime("%Y-%m-%d")
    path = csv_dir / f"{day}.csv"
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def load_csv_dir(csv_dir: Path, db_path: Path) -> int:
    total = 0
    for path in sorted(csv_dir.glob("*.csv")):
        with path.open(newline="", encoding="utf-8") as fh:
            rows = [{k: (v if v != "" else None) for k, v in r.items()} for r in csv.DictReader(fh)]
        total += save_sqlite(rows, db_path)
    return total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parks", type=int, nargs="+", default=DEFAULT_PARKS, help="Queue-Times park ids (default: 65)")
    ap.add_argument("--db", type=Path, help="SQLite file to write to")
    ap.add_argument("--csv-dir", type=Path, help="folder for one CSV per Orlando day (good for GitHub)")
    ap.add_argument("--load-csv", type=Path, metavar="DIR", help="load every CSV in DIR into --db, then stop")
    ap.add_argument("--keep-closed-parks", action="store_true",
                    help="also save readings when no ride in the park is open (off by default)")
    ap.add_argument("--from-file", type=Path, help=argparse.SUPPRESS)  # offline testing: saved API JSON
    args = ap.parse_args(argv)

    if args.load_csv:
        if not args.db:
            ap.error("--load-csv needs --db")
        print(f"added {load_csv_dir(args.load_csv, args.db)} new rows to {args.db}")
        return 0
    if not (args.db or args.csv_dir):
        ap.error("give --db and/or --csv-dir")

    fetched_at = datetime.now(timezone.utc)
    all_rows, failures = [], 0
    for park_id in args.parks:
        try:
            payload = json.loads(args.from_file.read_text()) if args.from_file else fetch_park(park_id)
        except Exception as err:  # one park failing shouldn't lose the others
            failures += 1
            print(f"warning: {err}", file=sys.stderr)
            continue
        rows = to_rows(park_id, payload, fetched_at)
        if not args.keep_closed_parks and not any(r["is_open"] for r in rows):
            print(f"park {park_id}: no rides open, nothing saved")
            continue
        all_rows.extend(rows)
        open_n = sum(r["status"] == "open" for r in rows)
        print(f"park {park_id}: {len(rows)} rides, {open_n} open with a posted wait")

    if all_rows:
        if args.db:
            print(f"sqlite: {save_sqlite(all_rows, args.db)} new rows -> {args.db}")
        if args.csv_dir:
            print(f"csv: {save_csv(all_rows, args.csv_dir, fetched_at)} rows -> {args.csv_dir}")
    return 1 if failures == len(args.parks) else 0


if __name__ == "__main__":
    sys.exit(main())
