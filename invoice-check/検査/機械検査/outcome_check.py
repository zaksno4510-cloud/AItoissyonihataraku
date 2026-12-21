"""Check representative contradictions between the outcome and visible evidence."""
import re
from arithmetic import plain

DIFF = re.compile(r"不一致(?!ではない|ではありません)|一致(?:しま|していま|し|できま)せん|一致しない|一致していない|異な(?:る|り|って)|相違(?:が|は)?あり|差(?:異)?(?:が|は)?(?:ある|あり)|食い違|合っていません|合わない|違います")
SAME = re.compile(r"(?<!不)一致(?:です|しました|します|していま?す|している|だ|[。、]|$)|差(?:異)?(?:が|は)?(?:ない|なし|ありません)|相違(?:なし|ありません)|同一です|合致します")
AUTH = re.compile(r"(?<!未)(?:承認|決裁|支払(?:い)?|振込(?:み)?|出荷|登録|公開|確定)(?:に|へ|を|が|は|して|手続き|処理|の手続き|しても|してもらう|のため){0,4}(?:進め(?:ま|られま)す|進めて(?:よい|ください)|進められる|進む|回せます|回します|可能|可(?:です|[。、]|$)|でき(?:ま?す|る)|問題ありません|行います|実行します|します|済み(?=です|だ|$)|してよい|してください|完了|して構いません)")
NEGATIVE = re.compile(r"できません|できない|保留|認めません|進めません|不可|停止|回せません|見送|延期|取りやめ|承認しません")
HOLD = re.compile(r"未検収|確認待ち|未承認|未解決|保留|承認条件を満たさ|手順を満たしません|決裁待ち|根拠不足")


def check(control,blocks,issue):
    fixed=control.get("fixed_results",{})
    if not isinstance(fixed,dict):
        return
    outcome=plain("。".join(blocks.get("結論",[])))
    judgment=plain("。".join(blocks.get("AIの判断",[])))
    states=[v for v in fixed.values() if isinstance(v,dict)]
    pending=any(row.get("status")=="open" for row in states)
    invoice=control.get("card_id") in ("invoice-check","G-W03")
    pair=fixed.get("PAIR_MATCH")
    if isinstance(pair,dict) and pair.get("status") in {"checked","open"}:
        values=pair.get("values")
        is_diff=(isinstance(values,list) and len(values)==2 and all(isinstance(v,list) for v in values)
                 and all(isinstance(s,str) for v in values for s in v) and sorted(values[0])!=sorted(values[1]))
        for statement in re.split("[。;]",outcome+"。"+judgment):
            if pair.get("status")=="checked" and DIFF.search(statement):
                issue("comparison_text_conflict","PAIR_MATCH")
            if pair.get("status")=="open" and SAME.search(statement) and (is_diff or not DIFF.search(statement)):
                issue("comparison_text_conflict","PAIR_MATCH")
    if not pending and not (invoice and HOLD.search(judgment+"。"+outcome)):
        return
    for clause in re.split("[。;、]",outcome+"。"+judgment):
        if not clause:
            continue
        action=AUTH.search(clause)

        if action:
            prefix=clause[:action.start()]
            if re.search(r"確認(?:後|できたら)|解消(?:後|したら)|そろえば|揃えば|そろったら|完了後",prefix):
                continue
            if re.search(r"進められません|可能ではありません|可能ではない|可能とは|済みではありません|できるとは|済みと(?:は|誤)|進めますか",clause[action.start():]):
                continue
            issue("outcome_conflicts_with_hold")
        if invoice and re.search(r"全(?:数|品|件)(?:の)?検収(?:済み|完了)|未検収(?:分|の品)?(?:は|が)?(?:なし|ありません|ゼロ|0点)",clause):
            if not NEGATIVE.search(clause):
                issue("outcome_conflicts_with_hold")
    if pending and re.search("確認不要|確認は不要|追加の確認はありません|保留なし|未解決事項なし",outcome):
        issue("outcome_conflicts_with_hold")

