import io
import json
import random
import sqlite3
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from marketnews import news, prices, report, scoring
from marketnews.config import JST, MARKETS
from marketnews.db import connect, stamp
from marketnews.net import FetchError

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def jst(*a):
    return datetime(*a, tzinfo=JST)


def weekdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(1)
    return out


def add(con, created, market="NIKKEI", horizon=1, p=0.6, version="v1", why="根拠"):
    con.execute("INSERT INTO forecasts(created_at,version,model,market,horizon,p_up,rationale,invalidation)"
                " VALUES(?,?,?,?,?,?,?,?)", (stamp(created), version, "test", market, horizon, p, why, "条件"))


def put(con, market, rows):
    con.executemany("INSERT INTO prices VALUES(?,?,?,?)", [(market, d, v, stamp(NOW)) for d, v in rows])


class News(unittest.TestCase):
    def feed(self, body):
        return f'<?xml version="1.0"?><rss><channel><title>x</title>{body}</channel></rss>'.encode()

    def test_feed(self):
        items = news.parse_feed(self.feed(
            "<item><title> A &amp;amp; B </title><link>https://e.org/1</link>"
            "<description>&lt;p&gt;" + "あ" * 400 + "&lt;/p&gt;</description>"
            "<pubDate>Tue, 29 Dec 2026  09:00:00 EST</pubDate></item>"
            "<item><title>bad</title><link>javascript:alert(1)</link></item>"))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "A & B")
        self.assertEqual(len(items[0]["summary"]), 301)
        self.assertEqual(stamp(items[0]["published"]), "2026-12-29T14:00:00Z")

    def test_bad_feeds(self):
        for raw in (b"<html>Access Denied", self.feed(""), b"<!DOCTYPE x><rss/>"):
            with self.assertRaises(FetchError):
                news.parse_feed(raw)

    def test_duplicates(self):
        con = connect(":memory:")
        items = news.parse_feed(self.feed("<item><title>A</title><link>https://e.org/1</link></item>"))
        self.assertEqual((news.save(con, "s", items, NOW), news.save(con, "s", items, NOW)), (1, 0))

    def bls(self, rows, sid="CUSR0000SA0"):
        return json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"seriesID": sid, "data": [
            {"year": y, "period": p, "value": v} for y, p, v in rows]}]}}).encode()

    def test_bls(self):
        t = news.parse_bls(self.bls([("2026", "M01", "101.0"), ("2025", "M12", "100.0"), ("2025", "M13", "9")]))
        self.assertIn("2026年1月", t[0]["title"])
        self.assertIn("+1.0%", t[0]["title"])

    def test_bls_missing_month_has_no_change(self):
        t = news.parse_bls(self.bls([("2026", "M03", "101.0"), ("2026", "M02", "-"), ("2026", "M01", "100.0")]))
        self.assertNotIn("前月比", t[0]["title"])

    def test_one_failure_does_not_stop_others(self):
        con = connect(":memory:")
        good = self.feed("<item><title>A</title><link>https://e.org/1</link></item>")

        def fake(url, **kw):
            if "boj" in url or "bls" in url:
                raise FetchError("HTTP 403")
            return good
        with mock.patch.object(news, "fetch", fake):
            news.collect(con, NOW)
        ok = dict(con.execute("SELECT source,ok FROM source_status").fetchall())
        self.assertEqual((ok["news:FRB"], ok["news:ECB"], ok["news:日本銀行"], ok["news:BLS"]), (1, 1, 0, 0))


class Prices(unittest.TestCase):
    def test_ecb_zip_and_xml(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.csv", "Date,USD,JPY,\n2026-12-29,1.0662,173.57,\n2026-12-28,N/A,1,\n")
        self.assertEqual(prices.parse_ecb_zip(buf.getvalue()), {"2026-12-29": 162.7931})
        xml = b"<a><Cube><Cube time='2026-12-29'><Cube currency='USD' rate='1.0662'/><Cube currency='JPY' rate='173.57'/></Cube></Cube></a>"
        self.assertEqual(prices.parse_ecb_xml(xml), {"2026-12-29": 162.7931})

    def test_nikkei_encodings(self):
        text = '"データ日付","終値","始値"\n"2026/12/28","60,100.50","1"\n"2026/12/29","60755.81","1"\n"著作権の説明"\n'
        for enc in ("cp932", "utf-8-sig"):
            self.assertEqual(prices.parse_nikkei_csv(text.encode(enc)),
                             {"2026-12-28": 60100.5, "2026-12-29": 60755.81})
        with self.assertRaises(FetchError):
            prices.parse_nikkei_csv("a,b\n1,2".encode())

    def test_unsettled_value_is_not_saved(self):
        con = connect(":memory:")
        now = jst(2026, 12, 29, 15, 45)
        self.assertEqual(prices.save(con, "NIKKEI", {"2026-12-28": 1.0, "2026-12-29": 2.0}, now), 1)
        self.assertEqual(prices.save(con, "NIKKEI", {"2026-12-29": 2.0}, now + timedelta(hours=1)), 1)

    def test_key_never_leaks(self):
        raw = json.dumps({"Information": "your API key as SECRET123"}).encode()
        with self.assertRaises(FetchError) as c:
            prices.parse_alpha_vantage(raw)
        self.assertNotIn("SECRET123", str(c.exception))


class Scoring(unittest.TestCase):
    def setUp(self):
        self.con = connect(":memory:")

    def score(self, fid=1):
        scoring.score_due(self.con, NOW)
        return self.con.execute("SELECT * FROM scores WHERE forecast_id=?", (fid,)).fetchone()

    def test_base_is_first_close_after_forecast(self):
        put(self.con, "NIKKEI", [("2026-12-07", 100), ("2026-12-08", 110), ("2026-12-09", 105)])
        add(self.con, jst(2026, 12, 8, 7, 30))
        s = self.score()
        self.assertEqual((s["base_day"], s["target_day"], s["went_up"]), ("2026-12-08", "2026-12-09", 0))

    def test_new_york_morning_in_japan(self):
        # 日本の火曜7:30はNYの月曜17:30。月曜の終値は既知なので、基準は火曜の終値
        put(self.con, "SPY", [("2026-12-07", 100), ("2026-12-08", 101), ("2026-12-09", 102)])
        add(self.con, jst(2026, 12, 8, 7, 30), "SPY")
        self.assertEqual(self.score()["base_day"], "2026-12-08")

    def test_summer_time(self):
        self.assertEqual(stamp(prices.close_at("SPY", "2026-07-01")), "2026-07-01T20:00:00Z")
        self.assertEqual(stamp(prices.close_at("SPY", "2026-12-01")), "2026-12-01T21:00:00Z")

    def test_five_days_and_pending(self):
        ds = weekdays(date(2026, 12, 7), 6)
        put(self.con, "NIKKEI", [(d.isoformat(), 100 + i) for i, d in enumerate(ds[:5])])
        add(self.con, jst(2026, 12, 7, 7, 30), horizon=5)
        self.assertIsNone(self.score())
        put(self.con, "NIKKEI", [(ds[5].isoformat(), 200)])
        self.assertEqual(self.score()["target_day"], ds[5].isoformat())

    def test_tie_is_not_up(self):
        put(self.con, "US10Y", [("2026-12-08", 5.0), ("2026-12-09", 5.0)])
        add(self.con, jst(2026, 12, 8, 7, 30), "US10Y")
        self.assertEqual(self.score()["went_up"], 0)

    def test_gap_waits_for_data(self):
        put(self.con, "NIKKEI", [("2026-11-02", 1), ("2026-12-08", 2), ("2026-12-09", 3)])
        add(self.con, jst(2026, 11, 3, 7, 30))
        self.assertIsNone(self.score())

    def test_baseline_ignores_future(self):
        ds = weekdays(date(2026, 6, 1), 140)
        # 予想の前は毎日上昇、後は毎日下落
        put(self.con, "NIKKEI", [(d.isoformat(), 100 + i if i < 100 else 300 - i) for i, d in enumerate(ds)])
        add(self.con, datetime.combine(ds[100], datetime.min.time(), JST) + timedelta(hours=7))
        self.assertEqual(self.score()["p_baseline"], 1.0)

    def test_ex_dividend(self):
        put(self.con, "SPY", [("2026-12-17", 100), ("2026-12-18", 99)])
        add(self.con, jst(2026, 12, 17, 7, 30), "SPY")
        self.assertEqual(self.score()["ex_dividend"], 1)

    def test_records_cannot_change(self):
        add(self.con, jst(2026, 12, 8, 7, 30))
        for sql in ("UPDATE forecasts SET p_up=1", "DELETE FROM forecasts",
                    "INSERT OR REPLACE INTO forecasts SELECT id,created_at,version,model,market,horizon,"
                    "0.9,rationale,invalidation,news_ids FROM forecasts"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql)

    def test_same_base_counts_last_only(self):
        put(self.con, "NIKKEI", [("2026-12-10", 100), ("2026-12-11", 101)])
        for d, p in ((9, 0.2), (10, 0.7)):
            add(self.con, jst(2026, 12, d, 7, 30), p=p)
        self.score()
        self.assertEqual([r["p_up"] for r in scoring.counted_rows(self.con, "v1", 1)], [0.7])


class Evaluation(unittest.TestCase):
    def build(self, skill, days=120, seed=1):
        con, rng = connect(":memory:"), random.Random(seed)
        ds = weekdays(date(2026, 1, 5), days + 2)
        for m in MARKETS:
            ups = [rng.random() < 0.5 for _ in ds]
            v, rows = 100.0, []
            for d, up in zip(ds, ups):
                v += 1 if up else -1
                rows.append((d.isoformat(), v + 1000))
            put(con, m, rows)
            for i in range(days):
                p = (0.7 if ups[i + 1] else 0.3) if rng.random() < skill else rng.choice((0.3, 0.7))
                add(con, datetime.combine(ds[i], datetime.min.time(), JST) + timedelta(hours=7, minutes=30), m, p=p)
        scoring.score_due(con, NOW)
        return con

    def test_skilled_passes(self):
        e = scoring.evaluate(self.build(0.6), "v1", runs=500)
        self.assertTrue(e["ready"] and e["passed"], e)

    def test_random_fails(self):
        for seed in range(5):
            e = scoring.evaluate(self.build(0, seed=seed), "v1", runs=500)
            self.assertTrue(e["ready"])
            self.assertFalse(e["passed"])

    def test_not_ready_before_120(self):
        self.assertFalse(scoring.evaluate(self.build(0.6, 119), "v1", runs=10)["ready"])

    def test_day_121_does_not_change_result(self):
        a = scoring.evaluate(self.build(0.6, 140), "v1", runs=200)
        con = self.build(0.6, 140)
        add(con, jst(2026, 12, 1, 7, 30), p=0.99)
        self.assertEqual(a["checks"], scoring.evaluate(con, "v1", runs=200)["checks"])


class Report(unittest.TestCase):
    def test_escapes_and_empty(self):
        con = connect(":memory:")
        self.assertIn("予想はまだありません", report.build(con, NOW))
        bad = "<script>alert(1)</script>"
        news.save(con, "FRB", [{"title": bad, "url": 'https://e.org/"x', "summary": bad,
                                "published": NOW, "key": "1"}], NOW)
        add(con, NOW, why=bad)
        page = report.build(con, NOW)
        self.assertNotIn("<script", page)
        self.assertNotIn('org/"x', page)


if __name__ == "__main__":
    unittest.main()
