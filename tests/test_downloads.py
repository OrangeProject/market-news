import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from marketnews import config, prices
from marketnews.db import connect

NOW = datetime(2027, 1, 10, tzinfo=timezone.utc)


class DownloadsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.con = Path(tmp.name), connect(":memory:")
        self.addCleanup(self.con.close)
        patch = mock.patch.object(config, "DOWNLOADS", self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, name, rows, age=0):
        p = self.dir / name
        p.write_text("データ日付,終値\n" + "".join(f'"{d}","{v}"\n' for d, v in rows), encoding="cp932")
        os.utime(p, (1_800_000_000 - age,) * 2)

    def run_import(self, now=NOW):
        prices.import_downloads(self.con, now)
        values = dict(tuple(r) for r in self.con.execute("SELECT day,value FROM prices ORDER BY day"))
        return values, self.con.execute("SELECT * FROM source_status").fetchone()

    def test_newest_file_is_used_and_kept(self):
        self.put("nikkei_stock_average_daily_jp.csv", [("2027/01/04", 100)], age=50)
        self.put("nikkei_stock_average_daily_jp (1).csv", [("2027/01/04", 100), ("2027/01/05", 101)])
        self.put("nikkei_stock_average_monthly_jp.csv", [("2027/01/06", 5)])
        values, status = self.run_import()
        self.assertEqual(values, {"2027-01-04": 100, "2027-01-05": 101})
        self.assertIn("2日分（2027-01-05まで）", status["message"])
        self.assertEqual(len(list(self.dir.iterdir())), 3)

    def test_wrong_file_does_not_overwrite(self):
        self.put("nikkei_stock_average_daily_jp.csv", [("2027/01/04", 100)])
        self.run_import()
        self.put("nikkei_stock_average_daily_jp.csv", [("2027/01/04", 50), ("2027/01/05", 51)])
        values, status = self.run_import()
        self.assertEqual((values, status["ok"]), ({"2027-01-04": 100}, 0))

    def test_broken_or_missing(self):
        self.assertEqual(self.run_import(), ({}, None))
        self.put("nikkei_stock_average_daily_jp.csv", [])
        self.assertEqual(self.run_import()[1]["ok"], 0)
        with mock.patch.object(config, "DOWNLOADS", self.dir / "ない"):
            self.assertIn("開けません", self.run_import()[1]["message"])

    def test_stale_values_are_reported(self):
        self.put("nikkei_stock_average_daily_jp.csv", [("2027/01/04", 100)])
        self.assertEqual(self.run_import(NOW + timedelta(days=90))[1]["ok"], 1)
        self.assertIn("止まっています", self.run_import(NOW + timedelta(days=100))[1]["message"])
