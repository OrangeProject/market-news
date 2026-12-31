"""採点に使う値の収集。まだ確定していない当日の値は保存しない。"""
import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from . import config
from .config import KEY_FILE, MARKETS
from .db import set_status, stamp
from .net import FetchError, fetch, parse_xml

SETTLE = timedelta(hours=1)
ECB = "https://www.ecb.europa.eu/stats/eurofxref/"
UST = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
       "?data=daily_treasury_yield_curve&field_tdr_date_value=")


def close_at(market, day):
    m = MARKETS[market]
    return datetime.combine(date.fromisoformat(day), m.close, tzinfo=m.tz)


def save(con, market, rows, now):
    """rows: {日付: 値}。新しく増えた件数を返す。"""
    known = {r["day"] for r in con.execute("SELECT day FROM prices WHERE market=?", (market,))}
    rows = {d: v for d, v in rows.items() if v > 0 and close_at(market, d) + SETTLE <= now}
    con.executemany(
        "INSERT INTO prices VALUES(?,?,?,?) ON CONFLICT(market,day) DO UPDATE SET"
        " value=excluded.value, fetched_at=excluded.fetched_at WHERE value<>excluded.value",
        [(market, d, v, stamp(now)) for d, v in rows.items()])
    con.commit()
    return len(rows.keys() - known)


def parse_ecb_zip(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            text = z.read(z.namelist()[0]).decode("utf-8-sig")
        out = {}
        for row in csv.DictReader(io.StringIO(text)):
            try:
                out[date.fromisoformat(row["Date"]).isoformat()] = round(
                    float(row["JPY"]) / float(row["USD"]), 4)
            except ValueError:      # 欠測（N/A）
                continue
    except (zipfile.BadZipFile, KeyError, IndexError, UnicodeDecodeError):
        raise FetchError("ECBのデータを読めない") from None
    return out


def parse_ecb_xml(raw):
    out = {}
    for cube in parse_xml(raw).iter():
        if "time" in cube.attrib:
            r = {c.get("currency"): c.get("rate") for c in cube}
            if "USD" in r and "JPY" in r:
                out[cube.get("time")] = round(float(r["JPY"]) / float(r["USD"]), 4)
    if not out:
        raise FetchError("ECBのデータを読めない")
    return out


def parse_treasury(raw):
    out, day = {}, None
    for el in parse_xml(raw).iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "NEW_DATE" and el.text:
            day = el.text[:10]
        elif tag == "BC_10YEAR" and day and el.text:
            out[day] = float(el.text)
    return out


def parse_alpha_vantage(raw):
    try:
        doc = json.loads(raw)
    except ValueError:
        raise FetchError("Alpha Vantageの応答を読めない") from None
    series = doc.get("Time Series (Daily)")
    if not series:
        # 応答の文面にはキーが含まれることがあるため、そのまま表示しない
        raise FetchError("Alpha Vantageが値を返さなかった（回数制限、キーの誤り、対象外など）")
    return {d: float(v["4. close"]) for d, v in series.items()}


def parse_nikkei_csv(raw):
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise FetchError("CSVの文字コードを判別できない")
    col, out = None, {}
    for row in csv.reader(io.StringIO(text)):
        cells = [c.strip() for c in row]
        if col is None:
            for i, c in enumerate(cells):
                if c in ("終値", "Close", "Close Price", "Closing Price"):
                    col = i
            continue
        m = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", cells[0]) if cells else None
        if m and len(cells) > col:
            try:
                out[date(*map(int, m.groups())).isoformat()] = float(cells[col].replace(",", ""))
            except ValueError:
                continue
    if col is None or not out:
        raise FetchError("日付と終値の列が見つからない")
    return out


def _count(con, market):
    return con.execute("SELECT COUNT(*) FROM prices WHERE market=?", (market,)).fetchone()[0]


def _usdjpy(con, now):
    last = con.execute("SELECT MAX(day) FROM prices WHERE market='USDJPY'").fetchone()[0]
    recent = last and (now.date() - date.fromisoformat(last)).days < 60
    if recent and _count(con, "USDJPY") > 300:
        return parse_ecb_xml(fetch(ECB + "eurofxref-hist-90d.xml"))
    start = (now.date() - timedelta(days=800)).isoformat()
    return {d: v for d, v in parse_ecb_zip(fetch(ECB + "eurofxref-hist.zip")).items() if d >= start}


def _us10y(con, now):
    year = now.astimezone(MARKETS["US10Y"].tz).year
    # 年明け直後は前年分も読み、年末の値の取りこぼしを防ぐ
    back = 2 if _count(con, "US10Y") < 300 else (1 if now.month <= 2 else 0)
    out = {}
    for y in range(year - back, year + 1):
        out.update(parse_treasury(fetch(UST + str(y), timeout=90)))
    if not out:
        raise FetchError("米財務省の値が見つからない")
    return out


def _spy(con, now):
    key = KEY_FILE.read_text(encoding="utf-8-sig").strip() if KEY_FILE.exists() else ""
    if not key:
        raise FetchError("APIキーが未設定（READMEの手順2）")
    return parse_alpha_vantage(fetch("https://www.alphavantage.co/query?" + urlencode(
        {"function": "TIME_SERIES_DAILY", "symbol": "SPY", "outputsize": "compact", "apikey": key})))


def collect(con, now):
    for market, job in {"USDJPY": _usdjpy, "US10Y": _us10y, "SPY": _spy}.items():
        try:
            n = save(con, market, job(con, now), now)
            set_status(con, f"price:{market}", True, f"新しい値{n}日分", now)
        except FetchError as e:
            set_status(con, f"price:{market}", False, str(e), now)


def import_nikkei(con, path, now):
    rows = parse_nikkei_csv(path.read_bytes())
    # 別の指数のファイルなどで、保存済みの値を壊さないようにする
    for r in con.execute("SELECT day,value FROM prices WHERE market='NIKKEI'"):
        if r["day"] in rows and abs(rows[r["day"]] / r["value"] - 1) > 0.01:
            raise FetchError(f"CSVの値が保存済みの値と違うため、取り込みませんでした（{r['day']}）")
    n = save(con, "NIKKEI", rows, now)
    last = con.execute("SELECT MAX(day) FROM prices WHERE market='NIKKEI'").fetchone()[0]
    set_status(con, "price:NIKKEI", True, f"新しい値{n}日分（{last}まで）", now)
    return n


def import_downloads(con, now):
    """ダウンロードフォルダーにある最新の日経平均CSVを読み込む。ファイルは消さない。"""
    try:
        files = [p for p in config.DOWNLOADS.iterdir() if re.fullmatch(config.NIKKEI_CSV, p.name, re.I)]
        if files:
            import_nikkei(con, max(files, key=lambda p: p.stat().st_mtime), now)
    except (FetchError, OSError) as e:
        text = str(e) if isinstance(e, FetchError) else "ダウンロードフォルダーのCSVを開けませんでした"
        set_status(con, "price:NIKKEI", False, text, now)
        return
    last = con.execute("SELECT MAX(day) FROM prices WHERE market='NIKKEI'").fetchone()[0]
    if last and (now.date() - date.fromisoformat(last)).days > config.NIKKEI_STALE_DAYS:
        set_status(con, "price:NIKKEI", False, f"値が{last}で止まっています。公式サイトから新しいCSVをダウンロードしてください", now)
