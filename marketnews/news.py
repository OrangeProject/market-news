"""ニュースの収集。見出し、日時、リンク、短い要約だけを保存する。"""
import html
import json
import re
from datetime import timezone
from email.utils import parsedate_to_datetime

from .config import BLS_SERIES, NEWS_FEEDS
from .db import set_status, stamp
from .net import FetchError, fetch, parse_xml

SUMMARY_MAX = 300
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"


def clean(text):
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_date(text):
    try:
        dt = parsedate_to_datetime(re.sub(r"\s+", " ", text or "").strip())
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def parse_feed(raw):
    items = []
    for item in parse_xml(raw).iter("item"):
        title = clean(item.findtext("title"))
        url = (item.findtext("link") or "").strip()
        if not title or not re.match(r"https?://", url):
            continue
        summary = clean(item.findtext("description"))
        if summary == title:
            summary = ""
        if len(summary) > SUMMARY_MAX:
            summary = summary[:SUMMARY_MAX].rstrip() + "…"
        items.append({"title": title, "url": url, "summary": summary,
                      "published": parse_date(item.findtext("pubDate")), "key": f"{url}|{title}"})
    if not items:
        raise FetchError("記事が見つからない")
    return items


def parse_bls(raw):
    try:
        doc = json.loads(raw)
        if doc["status"] != "REQUEST_SUCCEEDED":
            raise FetchError("BLSが要求を処理しなかった")
        items = []
        for series in doc["Results"]["series"]:
            name, kind = BLS_SERIES[series["seriesID"]]
            # 欠測は "-" で入るため除く
            rows = [(int(r["year"]) * 12 + int(r["period"][1:]) - 1, float(r["value"]))
                    for r in series["data"]
                    if re.fullmatch(r"M(0[1-9]|1[0-2])", r["period"])
                    and re.fullmatch(r"-?[\d.]+", r["value"])]
            if not rows:
                continue
            rows.sort()
            month, value = rows[-1]
            prev = rows[-2][1] if len(rows) > 1 and rows[-2][0] == month - 1 else None
            if kind == "pct":
                text = f"指数 {value}"
                if prev:
                    text += f"（前月比 {(value / prev - 1) * 100:+.1f}%、本アプリで計算）"
            elif kind == "jobs":
                text = f"{value / 10:,.1f}万人"
                if prev is not None:
                    text += f"（前月差 {(value - prev) / 10:+.1f}万人、本アプリで計算）"
            else:
                text = f"{value}%" + (f"（前月 {prev}%）" if prev is not None else "")
            sid = series["seriesID"]
            items.append({"title": f"{name} {month // 12}年{month % 12 + 1}月: {text}",
                          "url": f"https://data.bls.gov/timeseries/{sid}", "summary": "季節調整済み",
                          "published": None, "key": f"BLS|{sid}|{month}|{value}"})
    except (KeyError, ValueError, TypeError):
        raise FetchError("BLSの応答を読めない") from None
    if not items:
        raise FetchError("BLSの値が見つからない")
    return items


def save(con, source, items, now):
    before = con.total_changes
    con.executemany(
        "INSERT OR IGNORE INTO news(source,title,url,summary,published_at,fetched_at,item_key)"
        " VALUES(?,?,?,?,?,?,?)",
        [(source, i["title"], i["url"], i["summary"],
          stamp(i["published"]) if i["published"] else None, stamp(now), i["key"]) for i in items])
    con.commit()
    return con.total_changes - before


def collect(con, now):
    jobs = {name: (lambda u=url: parse_feed(fetch(u))) for name, (_, url) in NEWS_FEEDS.items()}
    jobs["BLS"] = lambda: parse_bls(fetch(BLS_URL, body={"seriesid": list(BLS_SERIES)}))
    for name, job in jobs.items():
        try:
            set_status(con, f"news:{name}", True, f"新着{save(con, name, job(), now)}件", now)
        except FetchError as e:
            set_status(con, f"news:{name}", False, str(e), now)
