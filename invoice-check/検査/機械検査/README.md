# 請求照合報告の機械検査（詳細）

[請求照合チェックの仕組み](../../請求照合チェックの仕組み.md) と
[出力の作法](../../出力の作法.md) に沿った報告を、着手時の記録と照合します。
このフォルダのプログラムは請求照合専用で、配布外のファイルに依存しません。
市場調査の検査（比較調査など）はこのパックの対象外です。

## 手順

1. 着手時に、依頼文から request.json を作る。確認できる一件ごとに items へ記録し、
   必要な計算・資料・確認のID一覧（required_calculations / required_sources /
   required_checks）、固定確認計画（fixed_plan）、要件確認（requirements_review）、
   目的・作業の承認記録（approvals）を控える。出来上がった本文から作り直さない
   （落とした項目まで検査から消えるため）
2. 請求・発注・納品を構造化入力にして `check_invoice.py` で照合し、
   結果（合否・入力ファイルのSHA-256・不一致件数・警告件数・再計算した合計）を
   control.json の invoice_check に記録する
3. 実際に利用者に見せる報告Markdownを用意する。5項目
   （結論→AIの判断→対応した内容・計算方法→AIが間違いやすいところ→次にお願いすること）
   の順に、見出しを各一つ置く
4. 正式な提出検査を実行する：

   ```bash
   python3 check_report.py control.json report.md --submission request.json
   ```

   終了コード0かつ `submission_checks_passed` が true の場合のみ検査通過。
   1は原稿を直して再検査、2は入力を確かめる

`--work-report` 単独は構造・数値登録の確認用であり、正式検査ではありません。
出力にその旨が明示され、`submission_checks_passed` は常に false です。
初回案内など表示だけの点検は `--display-only`、未検査下書きの表示点検は
`--audit-draft` を使います。どちらも提出可否は判定しません。

## 固定確認（invoice_rules.json）

請求照合に必要な固定確認だけを同梱しています。着手時に
`python3 fixed_checks.py invoice-check` で計画（fixed_plan）と各確認の説明を取得し、
request.json にそのまま記録します。提出時には control.json の fixed_results に
確認ごとの結果を記録します。

- status は `checked`（照合済み）か `open`（未解決）
- `checked` には finding（何を見てどうだったか）と、実際に読んだ資料の
  source_ids が必要です
- `open` には check_id（人へ依頼する確認のID）と notice（結論かAIの判断に
  そのまま表示する保留の文言）が必要です
- ルールファイルのSHA-256が配布時と一致しなければ入力不備（終了コード2）です。
  `python3 verify_catalog.py` で単体確認できます

## 検査用JSON（control.json）

- card_id は `invoice-check`。sources / decisions / required_checks は
  固有の id を持つリスト
- sources は資料用途判定の入力（origin / document / revision / locator /
  scope_confirmed / current_task_output / purpose / authority / verified）に
  read を加える。read は実際に該当箇所を読めた場合のみ true
- decisions は anchors（報告中の判断を特定する短い語の配列）と basis を持つ。
  資料が根拠なら basis は sources、source_ids に資料IDを並べ、判断の段落に
  資料の該当箇所（locator）かリンクを表示する。未確認なら basis は unverified とし、
  本文に「未確認」を表示する。文章整理のみなら basis は task_only
- required_checks は owner（担当）/ target（資料と対象）/ action（確認すること）。
  「次にお願いすること」で担当者ごとに一行にまとめる。必要な人の作業がゼロと
  確認できた場合のみ空配列とし、「追加の確認はありません」の一行だけにする
- number_records は重要な数値を本文作成前に登録する。該当なしは空配列を明示する
  - reported（原票記載値）：subject / result / source / designation
  - computed（再計算値）：subject / result / source / formula / tool。
    式はプログラムで再計算され、同じ段落に表示されること
  - uncomputed（未計算）：subject / formula / missing。「未計算」とともに示す
- 結論中の数値は number_records / registered_numbers / invoice_check の
  再計算結果に登録された値と照合され、未登録の数値は不合格になります。
  日付と請求番号などの識別子は数値として扱いません
- invoice_check は請求照合器の実行記録（status / input_sha256 /
  issue_count / warning_count / summary）。正式提出検査では必須です

## 依頼記録（request.json）

- items は着手時に確定した依頼項目（id / section / anchors）。
  最終原稿に合わせて未解決の依頼を取り除かない
- required_calculations / required_sources / required_checks は着手時に控えたID一覧。
  報告側の記録に同じIDがなければ不合格
- fixed_plan は着手時の固定確認計画そのまま。提出時に差し替えると不合格
- requirements_review と report_work_ids は必須（省略できる経路はありません）。
  purpose_required は true とし、目的確認（purpose_review）を含めること。
  報告する作業には前提版（basis_revisions）が必要です
- approvals は目的（purpose）・作業（work）・成果物（artifact）・
  外部操作（external_operation）を別記録にし、提出検査では目的と作業が必須です。
  各記録に approver / utterance_ref（実在する発言の参照）/ approved_at /
  scope / subject_sha256（承認対象のハッシュ）/ case_id が必要です。
  内容が変われば対象のハッシュが変わり、承認は切れたものとして再承認します。
  ハッシュは変更検出であり、承認者本人の証明ではありません。
  AIが承認済みの記録を捏造してはいけません。外部操作の承認記録があっても、
  この検査は支払いなどの操作を許可しません

## 資料用途の判定

`material_roles.py 資料一覧JSON` で判定できます。資料名から用途を推定せず、
出所・版・対象・用途がそろわない資料は未解決（ROLE_UNRESOLVED）として、
必要な判断だけ確認待ちにします。今回の成果物を、その判断自身の根拠に戻しません。

## 照合の限界

この検査は、登録された判断・数値・確認事項・固定確認との対応と、
結論中の未登録数値を調べます。報告の全主張の真偽、原資料の真正性、
承認者本人の同一性は証明しません。原資料との読み合わせと、
人間の最終確認が別に必要です。検査できないときは未検査の下書きとして示し、
影響のある判断を保留してください。
