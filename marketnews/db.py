"""保存。時刻はすべてUTCの文字列（YYYY-MM-DDTHH:MM:SSZ）で持つ。"""
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS news(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '', published_at TEXT, fetched_at TEXT NOT NULL,
  item_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS prices(
  market TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL, fetched_at TEXT NOT NULL,
  PRIMARY KEY(market, day));
CREATE TABLE IF NOT EXISTS source_status(
  source TEXT PRIMARY KEY, ok INTEGER NOT NULL, message TEXT NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS forecasts(
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, version TEXT NOT NULL, model TEXT NOT NULL,
  market TEXT NOT NULL, horizon INTEGER NOT NULL CHECK(horizon IN (1,5)),
  p_up REAL NOT NULL CHECK(p_up BETWEEN 0 AND 1),
  rationale TEXT NOT NULL, invalidation TEXT NOT NULL, news_ids TEXT NOT NULL DEFAULT '[]',
  UNIQUE(created_at, version, market, horizon));
CREATE TABLE IF NOT EXISTS scores(
  forecast_id INTEGER PRIMARY KEY REFERENCES forecasts(id),
  base_day TEXT NOT NULL, base_value REAL NOT NULL,
  target_day TEXT NOT NULL, target_value REAL NOT NULL,
  went_up INTEGER NOT NULL, p_baseline REAL NOT NULL, ex_dividend INTEGER NOT NULL,
  scored_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS analyses(
  created_at TEXT PRIMARY KEY, version TEXT NOT NULL, model TEXT NOT NULL,
  summary TEXT NOT NULL, memo TEXT NOT NULL, given_ids TEXT NOT NULL, web_ids TEXT NOT NULL,
  web_searches INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS api_calls(
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, purpose TEXT NOT NULL, model TEXT NOT NULL,
  cost REAL NOT NULL, settled INTEGER NOT NULL DEFAULT 0, tokens_in INTEGER, tokens_out INTEGER,
  searches INTEGER, stop_reason TEXT, request_id TEXT);
"""
# 予想と採点は、後から書き換えも削除もできないようにする
for _t in ("forecasts", "scores", "analyses"):
    for _op in ("UPDATE", "DELETE"):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_t}_no_{_op.lower()} BEFORE {_op} ON {_t} "
                   f"BEGIN SELECT RAISE(ABORT, '{_t} は変更できません'); END;\n")


def connect(path):
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA recursive_triggers=ON")   # REPLACEによる上書きも防ぐ
    con.executescript(SCHEMA)
    return con


def stamp(dt):
    if dt.tzinfo is None:
        raise ValueError("時刻にタイムゾーンがない")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unstamp(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def set_status(con, source, ok, message, now):
    con.execute("INSERT OR REPLACE INTO source_status VALUES(?,?,?,?)",
                (source, int(ok), message, stamp(now)))
    con.commit()
