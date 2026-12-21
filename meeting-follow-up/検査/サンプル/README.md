# サンプル（すべて架空データ）

会議の後処理の提案・承認の正例・異常例です。
実在の会議・人物とは関係ありません。

| ファイル | 内容 | 期待する終了コード |
|---|---|---|
| 文字起こし.txt | 架空会議の文字起こし | — |
| 提案_正例.json | 正例。作業1件と未確認の質問1件、根拠付き | check 0 / preview 0 |
| 承認_正例.json | 正例の承認書（全変更を承認） | apply 0 |
| 承認_部分承認例.json | 部分承認の例（c1だけ承認） | apply 0、残りはcarryover |
| 提案_異常例_item_id重複.json | 同じ提案の中で案件IDが重複 | check 1 |
| 提案_異常例_型不正.json | 担当が文字列でない | check 1 |
| 提案_異常例_根拠なし.json | 根拠（evidence）が無い | check 1 |
| 提案_異常例_要約由来の決定.json | 要約だけを根拠に決定として確定しようとする | check 0 / preview 1 |

```bash
cd ..
python3 meeting_ops.py init /tmp/ledger.json
python3 meeting_ops.py check サンプル/提案_正例.json; echo $?
python3 meeting_ops.py preview /tmp/ledger.json サンプル/提案_正例.json /tmp/preview.json; echo $?
python3 meeting_ops.py apply /tmp/ledger.json サンプル/提案_正例.json サンプル/承認_正例.json /tmp/ledger_next.json --actor "確認者"; echo $?
python3 meeting_ops.py report /tmp/ledger_next.json /tmp/summary.md; echo $?
```

出力先が既存ファイル、または入力ファイルと同じ場所の場合は拒否されます（終了コード1）。
存在しない入力ファイルは入力不備（終了コード2）です。

受入試験の一式は `../受入試験.py` にあります。
