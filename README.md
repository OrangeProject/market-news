# 市場ニュース分析アプリ

ニュースと市場の値を集め、予想を採点して、日本語のレポートにまとめる。売買の推奨はしない。
決まりは [要件定義書](docs/要件定義書.md) にある。

## 状態
段階3。平日7:30に自動で予想を記録する（タスクスケジューラの `market-news`）。120営業日分がそろったら合否を判定する。

## 毎朝の自動実行（有料、確認なし）
- `report.bat`: 保存済みのデータでレポートを開く（無料）。
- `auto-off.bat`: 自動実行を止める。
- `auto-on.bat`: 自動実行を登録する。止めた後の再開にも使う。

動くのは、Windowsにサインインしている間だけ（画面のロック中は動く）。スリープ中や電源オフのときは起動せず、次に使える時に実行する。土日は予想をせず、1日に記録するのは1回だけ。
失敗した日は自動でやり直さない。レポートの「集めた状況」と `%LOCALAPPDATA%\market-news\auto.log` で原因を確認し、やり直す場合は次を実行する（有料）。

```powershell
schtasks /run /tn market-news
```

モデル、指示文、検索の設定、入手元を変えると、記録を守るため本番の予想は止まる。変える場合は `marketnews/config.py` の `LIVE_VERSION` も更新する。成績は最初から数え直しになる。

## 使い方
1. `run.bat` をダブルクリックする。収集のあと、レポートがブラウザで開く。AIは使わないため、無料。
2. S&P 500の値を集めるには、Alpha Vantageの無料キーを設定する。
   1. https://www.alphavantage.co/support/#api-key でキーを取得する。
   2. メモ帳にキーだけを貼り付け、`C:\dev\my-app\secrets\market-news-alphavantage.txt` という名前で保存する。
3. 日経平均は、3か月に1回ほど、公式サイト https://indexes.nikkei.co.jp/nkave/ から日次データのCSVをダウンロードする。
   - `ダウンロード` フォルダーに置いたままにすれば、次の自動実行か `run.bat` で取り込まれる。複数あれば最新のものを使い、ファイルは消さない。
   - ファイル名は `nikkei_stock_average_daily_jp.csv` のままにする（`(1)` などが付いてもよい）。
   - 値が100日を超えて更新されないと、レポートで知らせる。間が空いても、CSVに含まれる期間（約3年分）は後から採点できる。

別の場所にあるCSVは、次の方法で取り込む。

```powershell
cd C:\dev\my-app\market-news
.venv\Scripts\python -m marketnews import-nikkei "CSVのパス"
```

## AIの試運転（有料、初回の実績は約0.5ドル）
1. Claude APIの商用規約を読み、個人で利用してよいかを確認する。
2. https://platform.claude.com でアカウントを作り、クレジットを購入する。Claude Proなどの料金とは別にかかる。
3. Consoleの設定で、月の利用上限を20ドルにする。アプリの計算がずれた場合の備えになる。
4. APIキーを作り、メモ帳でキーだけを `C:\dev\my-app\secrets\market-news-anthropic.txt` に保存する。
5. `trial.bat` をダブルクリックし、費用の目安を確認して `y` を入力する。

試運転の予想は成績に数えない。1日3回まで実行できる。AIに渡す内容だけを見る場合は、次を実行する（無料）。

```powershell
cd C:\dev\my-app\market-news
.venv\Scripts\python -m marketnews trial --dry-run
```

## テスト
```powershell
.venv\Scripts\python -m unittest
```

## 保存先
`%LOCALAPPDATA%\market-news`（`market-news.db` と `report.html`）。予想と採点は、保存後に変更できない。
