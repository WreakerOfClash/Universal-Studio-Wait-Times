"""Offline tests: python -m unittest discover tests"""
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect_waits as cw  # noqa: E402


def ts(minutes_ago):
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def sample(open_any=True):
    """Same shape as https://queue-times.com/parks/65/queue_times.json"""
    return {
        "lands": [
            {"id": 268, "name": "Hollywood", "rides": [
                {"id": 1, "name": "Open Ride", "is_open": open_any, "wait_time": 45, "last_updated": ts(3)},
                {"id": 2, "name": "Closed Ride", "is_open": False, "wait_time": 0, "last_updated": ts(3)},
                {"id": 3, "name": "Placeholder Ride", "is_open": open_any, "wait_time": 999, "last_updated": ts(3)},
                {"id": 4, "name": "Stale Ride", "is_open": open_any, "wait_time": 30, "last_updated": ts(240)},
                {"id": 5, "name": "Null Ride", "is_open": open_any, "wait_time": None, "last_updated": ts(3)},
            ]},
        ],
        "rides": [{"id": 6, "name": "Landless Ride", "is_open": open_any, "wait_time": 0, "last_updated": ts(3)}],
    }


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fixture = self.tmp / "sample.json"
        self.fixture.write_text(json.dumps(sample()))
        self.db = self.tmp / "waits.db"

    def rows(self):
        con = sqlite3.connect(self.db)
        out = {r[0]: r[1:] for r in con.execute("SELECT ride_id, status, posted_wait, raw_wait, land_name FROM waits")}
        con.close()
        return out

    def test_statuses_and_cleaning(self):
        self.assertEqual(cw.main(["--db", str(self.db), "--from-file", str(self.fixture)]), 0)
        r = self.rows()
        self.assertEqual(r[1], ("open", 45, 45, "Hollywood"))
        self.assertEqual(r[2], ("closed", None, 0, "Hollywood"))
        self.assertEqual(r[3], ("suspect", None, 999, "Hollywood"))
        self.assertEqual(r[4], ("stale", None, 30, "Hollywood"))
        self.assertEqual(r[5], ("suspect", None, None, "Hollywood"))
        self.assertEqual(r[6], ("open", 0, 0, None))

    def test_no_duplicates_when_polled_twice(self):
        for _ in range(2):
            cw.main(["--db", str(self.db), "--from-file", str(self.fixture)])
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM waits").fetchone()[0], 6)
        con.close()

    def test_closed_park_skipped_unless_asked(self):
        self.fixture.write_text(json.dumps(sample(open_any=False)))
        cw.main(["--db", str(self.db), "--from-file", str(self.fixture)])
        self.assertFalse(self.db.exists() and self.rows())
        cw.main(["--db", str(self.db), "--from-file", str(self.fixture), "--keep-closed-parks"])
        self.assertEqual(len(self.rows()), 6)

    def test_csv_then_load_matches_direct(self):
        csv_dir = self.tmp / "data"
        cw.main(["--csv-dir", str(csv_dir), "--from-file", str(self.fixture)])
        cw.main(["--csv-dir", str(csv_dir), "--from-file", str(self.fixture)])  # duplicate poll
        self.assertEqual(len(list(csv_dir.glob("*.csv"))), 1)
        cw.main(["--load-csv", str(csv_dir), "--db", str(self.db)])
        r = self.rows()
        self.assertEqual(len(r), 6)
        self.assertEqual(r[1], ("open", 45, 45, "Hollywood"))
        self.assertEqual(r[2], ("closed", None, 0, "Hollywood"))
        self.assertEqual(r[6], ("open", 0, 0, None))

    def test_network_failure_returns_error_code(self):
        cw.fetch_park = lambda pid: (_ for _ in ()).throw(RuntimeError("offline"))
        self.assertEqual(cw.main(["--db", str(self.db), "--parks", "65", "64"]), 1)


if __name__ == "__main__":
    unittest.main()
