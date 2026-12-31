"""設定。判定の決まり（docs/要件定義書.md の5章と6章）を変えるときは、文書も改定する。"""
import os
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
NEW_YORK = ZoneInfo("America/New_York")
FRANKFURT = ZoneInfo("Europe/Berlin")

DATA_DIR = Path(os.environ.get("MARKET_NEWS_DATA")
                or Path(os.environ["LOCALAPPDATA"]) / "market-news")
KEY_FILE = Path(r"C:\dev\my-app\secrets\market-news-alphavantage.txt")
CLAUDE_KEY_FILE = Path(r"C:\dev\my-app\secrets\market-news-anthropic.txt")
DOWNLOADS = Path.home() / "Downloads"
NIKKEI_CSV = r"nikkei_stock_average_daily_jp( ?\(\d+\))?\.csv"     # 同じ名前が重なると (1) などが付く
NIKKEI_STALE_DAYS = 100      # 日経平均の値がこれより古くなったら、レポートで知らせる
USER_AGENT = "market-news-personal/0.1"


@dataclass(frozen=True)
class Market:
    name: str
    unit: str
    close: time        # 値が決まる現地時刻
    tz: ZoneInfo
    note: str
    decimals: int = 2


MARKETS = {
    "NIKKEI": Market("日経平均", "円", time(15, 30), JST, "終値"),
    "SPY": Market("S&P 500", "ドル", time(16, 0), NEW_YORK, "連動するETF「SPY」の終値"),
    "USDJPY": Market("ドル円", "円", time(14, 15), FRANKFURT, "ECB参照レートから計算"),
    "US10Y": Market("米10年債利回り", "%", time(15, 30), NEW_YORK, "米財務省の日次利回り"),
}

NEWS_FEEDS = {
    "FRB": ("米連邦準備制度理事会", "https://www.federalreserve.gov/feeds/press_all.xml"),
    "FRB講演": ("米連邦準備制度理事会", "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml"),
    "日本銀行": ("日本銀行", "https://www.boj.or.jp/rss/whatsnew.xml"),
    "ECB": ("欧州中央銀行", "https://www.ecb.europa.eu/rss/press.html"),
    "BEA": ("米経済分析局", "https://apps.bea.gov/rss/rss.xml"),
}

WEB_SOURCE = "Web"

# 系列ID: (名前, 表示のしかた)
BLS_SERIES = {
    "CUSR0000SA0": ("米消費者物価指数（総合）", "pct"),
    "CUSR0000SA0L1E": ("米消費者物価指数（食品・エネルギーを除く）", "pct"),
    "WPSFD4": ("米生産者物価指数（最終需要）", "pct"),
    "CES0000000001": ("米非農業部門の雇用者数", "jobs"),
    "LNS14000000": ("米失業率", "rate"),
}

# AIの分析。モデル、強さ、検索回数、指示文、入手元を変えると、記録の版が自動で変わる
MODEL = "claude-opus-5-6"
PROCEDURE = 2                # AIに渡す資料の作り方や、応答の処理を変えたら1つ増やす
LIVE_VERSION = "live-9c155f1d"   # 本番で固定した条件。変えると成績は最初から数え直しになる
EFFORT = "medium"
MAX_TOKENS = 16_000
MAX_SEARCHES = 5
MAX_RESUMES = 2
NEWS_DAYS = 4
MAX_NEWS = 60
TRIALS_PER_DAY = 3

# 費用（ドル）。単価は 2026-12-31 に確認した100万トークンあたりの額
PRICE_INPUT, PRICE_OUTPUT, PRICE_CACHE_READ, PRICE_CACHE_WRITE = 4.0, 20.0, 0.2, 5.0
PRICE_SEARCH = 0.01          # 1回あたり
MONTHLY_CAP = 20.0
RESERVE_RESEARCH = 2.0       # 呼び出しの前に確保しておく額。実費が分かったら置き換える
RESERVE_FORECAST = 0.6

HORIZONS = (1, 5)            # 営業日
UP, DOWN = 0.55, 0.45        # 上昇・下落と表示する境目
MAX_GAP_DAYS = 12            # 値の間隔がこれを超えたら、データの欠けとみなす
BASELINE_WINDOW = 250
BASELINE_MIN = 60
EVAL_DAYS = 120
BOOTSTRAP_RUNS = 10_000
