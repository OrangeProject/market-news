"""日本語のHTMLレポート。外部から来た文字列は必ずエスケープする。"""
import json
from datetime import timedelta
from html import escape as h

from .config import DOWN, EVAL_DAYS, JST, MARKETS, MONTHLY_CAP, NEWS_FEEDS, UP, WEB_SOURCE
from .db import stamp, unstamp
from .ai import blocked, month_cost, skip_reason
from .scoring import evaluate, is_trial

CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--sub:#566173;--line:#dfe3ea;--link:#1d5fbf;--bad:#a83212}
@media(prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1b2129;--ink:#e6eaf0;--sub:#a2adbd;--line:#303946;--link:#8ab8ff;--bad:#ff9d80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 "Yu Gothic UI","Meiryo",sans-serif}
main{max-width:960px;margin:auto;padding:24px 16px 64px}h1{font-size:1.6rem;margin:0}h2{font-size:1.2rem;margin:36px 0 10px}h3{font-size:1rem;margin:18px 0 4px}
.sub{color:var(--sub);font-size:.88rem}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;min-width:0;overflow-wrap:anywhere}
.num{font-size:1.45rem;font-variant-numeric:tabular-nums}.bad{color:var(--bad);font-weight:600}a{color:var(--link)}
ul{margin:0;padding:0;list-style:none}li{padding:8px 0;border-top:1px solid var(--line)}li:first-child{border:0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
td:not(:last-child){white-space:nowrap}
"""


def jst(text):
    return unstamp(text).astimezone(JST).strftime("%m/%d %H:%M")


def direction(p):
    return "上昇" if p >= UP else "下落" if p <= DOWN else "中立"


def _prices(con):
    out = []
    for key, m in MARKETS.items():
        rows = con.execute("SELECT day,value FROM prices WHERE market=? ORDER BY day DESC LIMIT 2",
                           (key,)).fetchall()
        if rows:
            value = f"{rows[0]['value']:,.{m.decimals}f}{m.unit}"
            change = ""
            if len(rows) == 2:
                diff = rows[0]["value"] - rows[1]["value"]
                change = (f"{diff:+.2f}ポイント" if m.unit == "%"
                          else f"{diff / rows[1]['value']:+.2%}")
                change = f"前回比 {change}<br>"
            sub = f"{change}{rows[0]['day']}"
        else:
            value, sub = "未取得", "「集めた状況」を確認してください"
        out.append(f'<div class="card"><h3 style="margin-top:0">{h(m.name)}</h3>'
                   f'<div class="num">{h(value)}</div><div class="sub">{sub}<br>{h(m.note)}</div></div>')
    return f'<div class="grid">{"".join(out)}</div>'


def _text(text):
    """売買の推奨にあたる言い回しが混ざった文章は表示しない"""
    return "（売買の推奨にあたる表現が含まれたため、表示しません）" if blocked(text) else h(text)


def _links(con, ids):
    out = []
    for i in ids:
        r = con.execute("SELECT title,url FROM news WHERE id=?", (i,)).fetchone()
        if r and r["url"].startswith(("https://", "http://")):
            out.append(f'<a href="{h(r["url"])}" target="_blank" rel="noopener noreferrer">{h(r["title"])}</a>')
    return "、".join(out)


def _forecasts(con):
    last = con.execute("SELECT created_at,model,version FROM forecasts ORDER BY created_at DESC LIMIT 1").fetchone()
    if not last:
        return '<div class="card">予想はまだありません。AIの分析はまだ実行していません。</div>'
    label = "・<strong>試運転（成績に数えない）</strong>" if is_trial(last["version"]) else ""
    out = [f'<p class="sub">{jst(last["created_at"])}にAI（{h(last["model"])}）が作成{label}</p>']
    a = con.execute("SELECT * FROM analyses WHERE created_at=?", (last["created_at"],)).fetchone()
    if a:
        web = _links(con, json.loads(a["web_ids"]))
        out.append(f'<div class="card"><h3 style="margin-top:0">今日の要点</h3>{_text(a["summary"])}'
                   f'<details><summary>分析メモと出典</summary><p style="white-space:pre-wrap">{_text(a["memo"])}</p>'
                   f'<p class="sub">Web検索{a["web_searches"]}回。出典: {web or "特定できませんでした" if a["web_searches"] else "なし"}</p></details></div>')
    rows = con.execute("SELECT * FROM forecasts WHERE created_at=?", (last["created_at"],)).fetchall()
    for market, m in MARKETS.items():
        body = ""
        for r in sorted((r for r in rows if r["market"] == market), key=lambda r: r["horizon"]):
            src = _links(con, json.loads(r["news_ids"]))
            body += (f'<h3>{r["horizon"]}営業日後: {direction(r["p_up"])}'
                     f'<span class="sub">（上昇の確率 {r["p_up"]:.0%}）</span></h3>{_text(r["rationale"])}'
                     f'<div class="sub">外れる条件: {_text(r["invalidation"])}'
                     f'{"<br>根拠の記事: " + src if src else ""}</div>')
        if body:
            out.append(f'<div class="card" style="margin-top:12px"><strong>{h(m.name)}</strong>{body}</div>')
    return "".join(out)


def _record(con):
    versions = [r[0] for r in con.execute(
        "SELECT version FROM forecasts GROUP BY version ORDER BY MIN(created_at) DESC")]
    if all(is_trial(v) for v in versions):
        return '<div class="card">本番の記録はまだありません。試運転の予想は成績に数えません。</div>'
    out = []
    for v in versions:
        if is_trial(v):
            continue        # 試運転は成績に数えない
        for horizon, label in ((1, "1営業日後（合否の判定に使う）"), (5, "5営業日後（参考）")):
            e = evaluate(con, v, horizon)
            text = f"採点済み {e['scored']}件・{min(e['days'], EVAL_DAYS)}/{EVAL_DAYS}営業日"
            if e["scored"]:
                m, half, base = e["brier"]
                hit, n = e["hit"]
                text += (f"<br>予想のずれ（小さいほど良い）: AI {m:.3f}、常に50% {half:.3f}、"
                         f"直近の上昇割合 {base:.3f}<br>的中率: "
                         + (f"{hit:.1%}（中立を除く{n}件）" if n else "対象なし"))
            if horizon == 1:
                if e["ready"]:
                    items = "".join(f"<li>{'○' if ok else '×'} {h(name)}</li>" for name, ok in e["checks"])
                    text += (f"<h3>判定: {'合格' if e['passed'] else '不合格'}"
                             f"（{e['until']}までの{EVAL_DAYS}営業日）</h3><ul>{items}</ul>")
                else:
                    text += "<br>記録中のため、まだ合否は判定できません。"
            out.append(f'<div class="card" style="margin-bottom:12px"><h3 style="margin-top:0">{label}'
                       f'・版 {h(v)}</h3>{text}</div>')
    return "".join(out)


def _news(con, now):
    since = stamp(now - timedelta(days=4))
    groups = {}
    for r in con.execute(
            "SELECT * FROM news WHERE COALESCE(published_at,fetched_at)>=?"
            " ORDER BY COALESCE(published_at,fetched_at) DESC", (since,)):
        groups.setdefault(r["source"], []).append(r)
    if not groups:
        return '<div class="card">この期間のニュースはありません。</div>'
    out = []
    for source, rows in groups.items():
        items = "".join(
            f'<li><a href="{h(r["url"])}" target="_blank" rel="noopener noreferrer">{h(r["title"])}</a>'
            f'<div class="sub">{jst(r["published_at"]) if r["published_at"] else jst(r["fetched_at"]) + " に取得"}'
            f'{"・" + h(r["summary"]) if r["summary"] else ""}</div></li>' for r in rows)
        full = {"BLS": "米労働統計局", WEB_SOURCE: "AIがWeb検索で参照した記事"}.get(source) or NEWS_FEEDS.get(source, (source,))[0]
        out.append(f'<h3>{h(source)}<span class="sub">（出所: {h(full)}、{len(rows)}件）</span></h3>'
                   f'<div class="card"><ul>{items}</ul></div>')
    return "".join(out)


def _status(con):
    rows = {r["source"]: r for r in con.execute("SELECT * FROM source_status")}
    names = [(f"news:{n}", n) for n in (*NEWS_FEEDS, "BLS")] + [(f"price:{k}", m.name) for k, m in MARKETS.items()]
    if "ai" in rows:
        names.append(("ai", "AIの分析"))
    body = ""
    for key, name in names:
        r = rows.get(key)
        if r:
            state = "取得済み" if r["ok"] else '<span class="bad">失敗</span>'
            body += f"<tr><td>{h(name)}</td><td>{state}</td><td>{h(r['message'])}</td><td>{jst(r['checked_at'])}</td></tr>"
        else:
            body += f'<tr><td>{h(name)}</td><td><span class="bad">未取得</span></td><td>-</td><td>-</td></tr>'
    return (f'<div class="card scroll"><table><tr><th>入手元</th><th>状態</th><th>内容</th><th>確認</th></tr>'
            f'{body}</table></div>')


def _cost(con, now):
    n = con.execute("SELECT COUNT(*) FROM api_calls WHERE settled=0").fetchone()[0]
    note = f"<br>実費を確認できなかった呼び出しが{n}件あり、多めの見積もり額で数えています。" if n else ""
    return (f'<div class="card">今月のAIの費用（推計）: ${month_cost(con, now):.2f} / 上限 ${MONTHLY_CAP:.0f}'
            f'<br><span class="sub">正確な請求額はClaude Consoleで確認してください。{note}</span></div>')


def build(con, now):
    missing = con.execute("SELECT COUNT(*) FROM source_status WHERE ok=0").fetchone()[0]
    warn = f'<p class="bad">取得に失敗した入手元が{missing}件あります。下の「集めた状況」を確認してください。</p>' if missing else ""
    local = now.astimezone(JST)
    live = con.execute("SELECT 1 FROM analyses WHERE version LIKE 'live-%' LIMIT 1").fetchone()
    if live and local.hour >= 8 and skip_reason(con, now) is None:
        warn += '<p class="bad">今日の予想がまだ記録されていません。下の「集めた状況」を確認してください。</p>'
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>市場ニュースレポート</title><style>{CSS}</style></head><body><main>
<h1>市場ニュースレポート</h1><p class="sub">{now.astimezone(JST).strftime("%Y年%m月%d日 %H:%M")} 作成（時刻は日本時間）</p>{warn}
<h2>市場の値</h2>{_prices(con)}
<h2>AIの予想</h2>{_forecasts(con)}
<h2>これまでの成績</h2>{_record(con)}
<h2>直近4日間のニュース</h2>{_news(con, now)}
<h2>集めた状況</h2>{_status(con)}
<h2>費用</h2>{_cost(con, now)}
<p class="sub">この予想は市場全体についての実験的な記録です。売買の推奨や投資の助言ではありません。<br>
ドル円はECBの参照レート（ユーロ円÷ユーロドル）から本アプリで計算しています。<br>
BLS.gov cannot vouch for the data or analyses derived from these data after the data have been retrieved from BLS.gov.</p>
</main></body></html>"""
