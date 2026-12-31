"""採点と合否判定。決まりは docs/要件定義書.md の5章と6章。"""
import random
from collections import defaultdict
from datetime import date, timedelta

from .config import (BASELINE_MIN, BASELINE_WINDOW, BOOTSTRAP_RUNS, DOWN, EVAL_DAYS, JST,
                     MARKETS, MAX_GAP_DAYS, UP)
from .db import stamp, unstamp
from .prices import SETTLE, close_at


def is_ex_dividend(day):
    """SPYの配当落ち日の見込み（3・6・9・12月の第3金曜日）"""
    return day.month % 3 == 0 and day.weekday() == 4 and 15 <= day.day <= 21


def find_window(series, market, created, horizon):
    """予想の後に最初に決まる値と、その horizon 営業日後の値の位置を返す。"""
    base = next((i for i, (d, _) in enumerate(series) if close_at(market, d) > created), None)
    if base is None or base + horizon >= len(series):
        return None
    days = [created.astimezone(MARKETS[market].tz).date()]
    days += [date.fromisoformat(d) for d, _ in series[base:base + horizon + 1]]
    if any((b - a).days > MAX_GAP_DAYS for a, b in zip(days, days[1:])):
        return None         # データが欠けている。後で補えば採点できる
    return base, base + horizon


def baseline(series, market, created, horizon):
    """予想の時点で入手できた値だけで計算した、過去の上昇割合"""
    known = [v for d, v in series if close_at(market, d) + SETTLE <= created]
    ups = [b > a for a, b in zip(known, known[horizon:])][-BASELINE_WINDOW:]
    return sum(ups) / len(ups) if len(ups) >= BASELINE_MIN else 0.5


def score_due(con, now):
    done = 0
    for market in MARKETS:
        series = [(r["day"], r["value"]) for r in con.execute(
            "SELECT day,value FROM prices WHERE market=? ORDER BY day", (market,))]
        for f in con.execute(
                "SELECT * FROM forecasts WHERE market=? AND id NOT IN (SELECT forecast_id FROM scores)",
                (market,)).fetchall():
            created = unstamp(f["created_at"])
            window = find_window(series, market, created, f["horizon"])
            if window is None:
                continue
            (bd, bv), (td, tv) = series[window[0]], series[window[1]]
            d, end, ex = date.fromisoformat(bd) + timedelta(1), date.fromisoformat(td), False
            while market == "SPY" and d <= end:
                ex, d = ex or is_ex_dividend(d), d + timedelta(1)
            con.execute("INSERT INTO scores VALUES(?,?,?,?,?,?,?,?,?)",
                        (f["id"], bd, bv, td, tv, int(tv > bv),
                         baseline(series, market, created, f["horizon"]), int(ex), stamp(now)))
            done += 1
    con.commit()
    return done


def is_trial(version):
    return version.startswith("trial-")


def counted_rows(con, version, horizon):
    """採点の対象。基準日が同じ予想（休日など）は、最後のものだけを数える。"""
    latest = {}
    for r in con.execute(
            "SELECT f.*, s.base_day, s.target_day, s.went_up, s.p_baseline FROM forecasts f"
            " LEFT JOIN scores s ON s.forecast_id=f.id WHERE f.version=? AND f.horizon=?"
            " ORDER BY f.created_at", (version, horizon)):
        key = (r["market"], r["base_day"] or f"未採点{r['id']}")
        latest[key] = r
    return sorted(latest.values(), key=lambda r: r["created_at"])


def forecast_day(r):
    return unstamp(r["created_at"]).astimezone(JST).date()


def brier(rows):
    """（モデル、常に50%、直近の上昇割合）のブライアスコア"""
    n = len(rows)
    return tuple(sum((p(r) - r["went_up"]) ** 2 for r in rows) / n for p in
                 (lambda r: r["p_up"], lambda r: 0.5, lambda r: r["p_baseline"]))


def beats(rows):
    if not rows:
        return False
    m, half, base = brier(rows)
    return m < half and m < base


def hit_rate(rows):
    called = [r for r in rows if r["p_up"] >= UP or r["p_up"] <= DOWN]
    if not called:
        return None, 0
    return sum((r["p_up"] >= UP) == bool(r["went_up"]) for r in called) / len(called), len(called)


def bootstrap(rows, runs=BOOTSTRAP_RUNS, seed=20261230):
    weeks = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        w, y = weeks[forecast_day(r).isocalendar()[:2]], r["went_up"]
        err = (r["p_up"] - y) ** 2
        w[0] += (0.5 - y) ** 2 - err
        w[1] += (r["p_baseline"] - y) ** 2 - err
    weeks, rng, wins = list(weeks.values()), random.Random(seed), 0
    for _ in range(runs):
        pick = rng.choices(weeks, k=len(weeks))
        wins += sum(w[0] for w in pick) > 0 and sum(w[1] for w in pick) > 0
    return wins / runs


def evaluate(con, version, horizon=1, runs=BOOTSTRAP_RUNS):
    """最初の120営業日がそろうまで合否を出さない。121日目以降は判定に影響しない。"""
    rows = counted_rows(con, version, horizon)
    scored = [r for r in rows if r["base_day"]]
    out = {"scored": len(scored), "days": len({forecast_day(r) for r in scored}), "ready": False}
    if scored:
        out["brier"], out["hit"] = brier(scored), hit_rate(scored)
    days = sorted({forecast_day(r) for r in rows})[:EVAL_DAYS]
    if len(days) < EVAL_DAYS:
        return out
    target = [r for r in rows if forecast_day(r) <= days[-1]]
    if any(not r["base_day"] for r in target):
        return out
    first = [r for r in target if forecast_day(r) < days[EVAL_DAYS // 2]]
    second = [r for r in target if forecast_day(r) >= days[EVAL_DAYS // 2]]
    boot, (hit, _) = bootstrap(target, runs), hit_rate(target)
    markets = sum(beats([r for r in target if r["market"] == m]) for m in MARKETS)
    checks = [
        ("120営業日以上の記録がある", True),
        ("2つの比較対象より正確", beats(target)),
        (f"抽出し直した試算の95%以上で勝つ（{boot:.1%}）", boot >= 0.95),
        ("的中率が55%以上" + (f"（{hit:.1%}）" if hit is not None else "（対象なし）"),
         hit is not None and hit >= 0.55),
        ("前半と後半のどちらでも勝つ", beats(first) and beats(second)),
        (f"3市場以上で勝つ（{markets}市場）", markets >= 3),
    ]
    out.update(ready=True, checks=checks, passed=all(ok for _, ok in checks),
               until=days[-1].isoformat())
    return out
