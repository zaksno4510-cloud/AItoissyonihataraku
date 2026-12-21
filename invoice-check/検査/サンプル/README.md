# サンプル（すべて架空データ）

請求照合器と正式提出検査の正例・異常例です。実在の取引先・請求・口座とは関係ありません。
口座はハッシュのみで、実在の口座番号は含まれていません。

## 請求照合（check_invoice.py）

| ファイル | 内容 | 期待する終了コード |
|---|---|---|
| invoice_ok.json | 正例。明細・税・検収・口座・重複すべて一致 | 0（合格） |
| invoice_quantity_diff.json | 請求数量が発注・検収済み数量と違う | 1（停止） |
| invoice_unit_price_diff.json | 請求単価が発注単価と違う | 1（停止） |
| invoice_tax_rounding_diff.json | 税額の記載が四捨五入、ルールは切り捨て | 1（停止） |
| invoice_not_accepted.json | 未検収の明細が請求されている | 1（停止） |
| invoice_duplicate.json | 同じ請求番号が過去請求キーにある | 1（停止） |
| invoice_account_change.json | 振込先口座が登録済みと違い、確認済み記録がない | 1（停止） |
| invoice_tax_rule_missing.json | 税の丸め方式・単位が未指定 | 1（停止して質問） |

```bash
cd ../機械検査
python3 check_invoice.py ../サンプル/invoice_ok.json; echo $?
```

## 報告の正式提出検査（check_report.py --submission）

| ファイル | 内容 |
|---|---|
| report_ok.md | 正例の報告（5項目） |
| control_ok.json | 検査用JSON（判断・資料・数値記録・照合器の実行記録・固定確認結果） |
| request_ok.json | 着手時の依頼記録（依頼項目・固定確認計画・要件確認・承認記録） |

```bash
cd ../機械検査
python3 check_report.py ../サンプル/control_ok.json ../サンプル/report_ok.md \
  --submission ../サンプル/request_ok.json; echo $?
```

期待する終了コードは0で、`submission_checks_passed` が true になります。
結論に未登録の数値を足すと不合格（終了コード1）になります。
`--work-report` 単独は正式検査ではなく、`submission_checks_passed` は常に false です。

受入試験の一式は `../機械検査/test_invoice_pack.py` にあります。
