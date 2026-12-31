import argparse
import socket
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import ai, config, news, prices, report, scoring
from .db import connect, set_status
from .net import FetchError


def clock():
    return datetime.now(timezone.utc)


def trial(con, dry_run):
    """AIの試運転。成績には数えない。"""
    if dry_run:
        rows = ai.recent_news(con, clock())
        print("---- 調査の指示 ----", ai.RESEARCH, "---- 予想の指示 ----", ai.FORECAST,
              "---- 渡す資料 ----", ai.material(con, clock(), rows), sep="\n")
        print(f"\n版: {ai.version('trial')}、資料 {len(rows)}件。AIは呼び出していないため、費用はかかりません。")
        return 0
    try:
        client = ai.make_client()
        spent = ai.month_cost(con, clock())
        print(f"AIの試運転を1回行います。費用の目安は約0.7ドルです（今月 ${spent:.2f} / 上限 ${config.MONTHLY_CAP:.0f}）。")
        if input("実行しますか？ 実行する場合は y を入力: ").strip().lower() != "y":
            print("中止しました。費用はかかっていません。")
            return 0
        print("調査と予想をしています。数分かかることがあります。")
        ver = ai.run(con, client, clock)
        print(f"予想を保存しました（版 {ver}）。今回の費用（推計）: ${ai.month_cost(con, clock()) - spent:.2f}")
        return 0
    except (ai.AIError, EOFError) as e:
        text = str(e) or "入力を受け取れませんでした"
        set_status(con, "ai", False, text, clock())
        print(f"実行できませんでした: {text}")
        return 1


def wait_online(tries=20, pause=30):
    """スリープからの復帰直後など、ネットワークがつながるまで最大10分ほど待つ"""
    for i in range(tries):
        try:
            socket.create_connection(("api.anthropic.com", 443), timeout=10).close()
            return True
        except OSError:
            if i < tries - 1:
                time.sleep(pause)
    return False


def auto(con, online=True):
    """本番の予想。タスクスケジューラから確認なしで実行される。"""
    if reason := ai.skip_reason(con, clock()):
        print(reason)
        return 0
    try:
        if not online:
            raise ai.AIError("ネットワークにつながりませんでした")
        ver = ai.run(con, ai.make_client(), clock, "live")
        print(f"予想を保存しました（版 {ver}、今月 ${ai.month_cost(con, clock()):.2f}）")
        return 0
    except ai.AIError as e:
        text = str(e)
    except Exception:       # 画面がないため、記録に残してレポートの作成へ進む
        traceback.print_exc()
        text = "予期しないエラーが起きました（auto.log を確認）"
    set_status(con, "ai", False, text, clock())
    print(f"実行できませんでした: {text}")
    return 1


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="marketnews", description="市場ニュースの収集、予想、採点")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daily", help="収集、採点、レポート作成（AIなし、無料）")
    sub.add_parser("report", help="保存済みのデータでレポートだけを作る")
    sub.add_parser("import-nikkei", help="日経平均のCSVを読み込む").add_argument("path", type=Path)
    t = sub.add_parser("trial", help="収集のあと、AIの試運転を1回行う（有料、確認あり）")
    t.add_argument("--dry-run", action="store_true", help="AIを呼ばず、渡す内容だけを表示する（無料）")
    sub.add_parser("auto", help="毎朝の本番。収集、AIの予想、採点、レポート（有料、確認なし）")
    args = ap.parse_args()

    if args.cmd == "auto":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None:      # 画面なし（pythonw）で動くとき
            sys.stdout = sys.stderr = open(config.DATA_DIR / "auto.log", "a", encoding="utf-8", buffering=1)
        print(f"==== {clock().astimezone(config.JST):%Y-%m-%d %H:%M} 自動実行")
        online = wait_online()
    con, code = connect(config.DATA_DIR / "market-news.db"), 0
    if args.cmd in ("daily", "auto") or (args.cmd == "trial" and not args.dry_run):
        news.collect(con, clock())
        prices.collect(con, clock())
        prices.import_downloads(con, clock())
    if args.cmd == "import-nikkei":
        try:
            print(f"日経平均: 新しい値{prices.import_nikkei(con, args.path, clock())}日分を保存しました")
        except (FetchError, OSError) as e:
            print(f"読み込めませんでした: {e}")
            return 1
    if args.cmd == "trial":
        code = trial(con, args.dry_run)
        if args.dry_run:
            return code
    if args.cmd == "auto":
        code = auto(con, online)
    print(f"採点: {scoring.score_due(con, clock())}件")
    out = config.DATA_DIR / "report.html"
    out.write_text(report.build(con, clock()), encoding="utf-8")
    for r in con.execute("SELECT * FROM source_status ORDER BY source"):
        print(f"{'OK  ' if r['ok'] else '失敗'} {r['source']}: {r['message']}")
    print(f"レポート: {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
