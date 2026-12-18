# 検査プログラム（Navigatorから切り出し）

調べものの作法を、AIの自己申告ではなくプログラムで照合するための検査です。
Navigator v0.50 相談しながら進める版の `機械検査/` と、依存する
`設計前の確認/` の一部をそのまま切り出しています。Python 3 だけで動きます（追加ライブラリ不要）。

## 使い方

### 着手前：比較調査の条件確認

```bash
cd 機械検査
python3 market_guard.py 調査条件の入力例.json
```

終了コード 0 は受付条件を通過、1 は質問・確認・保留、2 は入力の不備。
条件が欠けていると、聞くべき質問を返します。相談版では目的確認の承認記録が必要です。

### 提出前：報告の照合

```bash
cd 機械検査
python3 check_report.py control.json report.md --submission request.json
# 市場調査は出典照合も付ける
python3 check_report.py control.json report.md --submission request.json --evidence-review review.json
```

終了コード 0 かつ `submission_checks_passed` が true の場合のみ、検査通過として扱います。
1 は原稿を直す、2 は入力を確かめる。内容を直したら再検査します。

検査用JSON（control.json / request.json / review.json）の作り方は
`機械検査/README.md` と `機械検査/比較調査.md` を参照してください。
利用者に入力を頼まず、AIまたは実行環境が用意します。

## 正直な留保

- 検査が通ることは、意味・事実の正しさの証明ではありません。原典との照合は別に行います
- チャット単体では送信を強制停止できません。実行環境が検査結果を使って提出を制御する形が本来です
- 検査を実行できない環境では、結論末尾に一度だけ「下書き（出力検査は未実施）」と明記します
