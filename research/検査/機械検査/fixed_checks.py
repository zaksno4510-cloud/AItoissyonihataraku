"""Determine internal checks before drafting and rederive them at submission."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from material_roles import classify

ROOT = Path(__file__).resolve().parents[1]
BASIC = ("SOURCE_OWNER", "MISSING_OR_UNKNOWN")
EXTRA = {"OH-01", "TM-01", "MR-01"}
# These comparisons concern an assertion of equality, never authority to act.
PAIR = {
    "AT-W01": "受付台帳と処理対象の識別子一覧",
    "F-H02": "原文の該当成分と表示の対応（同じ訳の転記は独立資料にしない）",
    "F-H08": "追跡対象と追跡済みのロット一覧",
    "M-H03": "支払先の登録内容と独立経路で確認した支払先",
    "C-H02": "当該工区の承認図面と使用図面の適用版",
    "MF-H02": "当該仕掛品の適用版と現場で使用する版",
    "SAL-H05": "承認された見積条件と注文条件",
}
PIN = "fb4aa41d0d9ea9ab339759b868b75c3a9e69bc52bbbd30e0ec9fb057198754d5"
FILES = ("業務本体/config/task_check_rules.json", "業務本体/config/fixed_check_catalog.json",
         "業務本体/source_workflows/TASK_TO_WORKFLOW_MAP.json", "業務本体/config/workflow_catalog.json",
         "業務別判断基準.json")


def resolve(task, mapping):
    keys = list(BASIC)
    for weakness in task["weak"]:
        keys.extend(mapping.get(weakness, []))
    if task["selective"] or task["population_required"]:
        keys.append("TOTAL_SCOPE")
    if task["external"]:
        keys.append("RECIPIENT_AND_PROMISE")
    if task["rev"] in ("semi", "irreversible"):
        keys.append("APPROVAL_CHANGES")
    if task["rev"] == "irreversible":
        keys.append("PREVIOUS_EXECUTION")
    return list(dict.fromkeys(keys))


def load():
    raw = [(ROOT / name).read_bytes() for name in FILES]
    digest = hashlib.sha256(b"".join(hashlib.sha256(b).digest() for b in raw)).hexdigest()
    if digest != PIN:
        raise ValueError("固定確認の設定が配布時から変わっています。元の設定と照合してください。")
    rules, catalog, table, workflows, criteria = map(json.loads, raw)
    tasks = {t["id"]: t for t in rules["tasks"]}
    cards = {w["id"]: w for w in workflows["workflows"]}
    rows = table["rows"]
    if len(tasks) != 112 or len(rows) != 112 or len(cards) != 82 or set(tasks) != {r["task_id"] for r in rows}:
        raise ValueError("作業一覧に不足か重複があります。")
    by_card = {}
    for row in rows:
        key = row["task_id"]
        t = tasks[key]
        if t["industry"] != row["industry"] or t["label"] != row["task_label"]:
            raise ValueError("作業と業種の対応が一致しません。")
        for card in row["workflow_card_ids"]:
            if key not in cards[card]["source_task_ids"] or cards[card]["industry"] != t["industry"]:
                raise ValueError("作業と業務の対応が一致しません。")
            by_card.setdefault(card, []).append(key)
    if len(by_card) != 46 or any(set(cards[c]["source_task_ids"]) != set(ids) for c,ids in by_card.items()):
        raise ValueError("作業の対応表が一致しません。")
    return tasks, catalog, by_card, criteria["workflow_cards"]


def prepare(card, data=None):
    tasks, catalog, by_card, criteria = data or load()
    if not isinstance(card,str) or card not in criteria:
        raise ValueError("業務カードの指定を確認してください。")
    if card in EXTRA:
        return {"plan": {"card_id":card,"scope":"separate"}, "guide":criteria[card]}
    ids = by_card.get(card, [])
    keys = list(BASIC)
    for key in ids:
        keys.extend(resolve(tasks[key], catalog["weakness_to_checks"]))
    labels = {key:catalog["items"][key]["label"] for key in dict.fromkeys(keys)}
    if not ids:
        labels["CARD_EVIDENCE"] = criteria[card]["first_evidence"]
    if card in PAIR:
        labels["PAIR_MATCH"] = PAIR[card]
    return {"plan":{"card_id":card,"version":PIN,"task_ids":ids,"checks":list(labels)},
            "guide":labels, "hold":criteria[card]["hold_and_handoff"]}


def clean(value):
    return isinstance(value,str) and value.strip().rstrip("。") not in (
        "", "-", "なし", "済", "確認済み", "確認済", "不明", "問題なし", "問題ありません",
        "該当なし", "対象外", "未確認", "OK", "TODO", "TBD", "確認しました", "資料にありません")


def pair_ok(row, refs):
    if len(refs) != 2:
        return False
    roots = [x.get("root_id") for x in refs]
    if not all(clean(s) for s in roots) or roots[0].strip().casefold() == roots[1].strip().casefold():
        return False
    parts = row.get("values")
    if not isinstance(parts,list) or len(parts)!=2:
        return False
    for group in parts:
        if not isinstance(group,list) or not group or not all(clean(s) and s==s.strip() for s in group):
            return False
        if len(group)!=len(set(group)):
            return False
    return sorted(parts[0]) == sorted(parts[1])


def review(control, request, sources, actions, blocks, issue):
    card = control["card_id"]
    wanted = prepare(card)["plan"]
    if card in EXTRA:
        if "fixed_plan" in request and request["fixed_plan"] != wanted:
            issue("fixed_plan_changed")
        if "fixed_results" in control:
            issue("fixed_result_set")
        return "separate"
    if request.get("fixed_plan") != wanted:
        issue("fixed_plan_changed")
    rows = control.get("fixed_results")
    if not isinstance(rows,dict) or set(rows)!=set(wanted["checks"]):
        issue("fixed_result_set")
        return "incomplete"
    exclusions = request.get("fixed_exclusions", {})
    if not isinstance(exclusions,dict) or not set(exclusions)<=set(rows):
        issue("fixed_exclusion_invalid")
        return "incomplete"
    for key, row in rows.items():
        if not isinstance(row,dict) or not clean(row.get("finding")):
            issue("fixed_finding_missing",key)
            continue
        state = row.get("status")
        if (key in exclusions) != (state=="outside"):
            issue("fixed_exclusion_invalid",key)
        links = row.get("source_ids", [])
        if not isinstance(links,list) or not all(isinstance(x,str) and x in sources for x in links) or len(set(links))!=len(links):
            issue("fixed_source_invalid",key)
            continue
        refs = [sources[x] for x in links]
        if any(x.get("read") is not True or classify(x)["role"] not in ("REFERENCE","REVIEW_TARGET")
               or not clean(x.get("document")) for x in refs):
            issue("fixed_source_invalid",key)
        if state=="open":
            action = row.get("check_id")
            if not isinstance(action,str) or action not in actions or action not in request.get("required_checks",[]):
                issue("fixed_handoff_missing",key)
            marker = row.get("notice")
            visible = blocks.get("結論",[])+blocks.get("AIの判断",[])
            if not clean(marker) or not any(marker in line for line in visible) or not re.search(
                    "保留|未確認|不足|見合わ|止め|できません|未検収|未確定|不一致|未解決|未計算|差異|確認待ち",marker):
                issue("fixed_notice_missing",key)
        elif state=="outside":
            if key in (*BASIC,"CARD_EVIDENCE") or not refs or "values" in row or exclusions.get(key)!=row["finding"]:
                issue("fixed_exclusion_invalid",key)
        elif state=="checked":
            if not refs:
                issue("fixed_source_invalid",key)
            if key=="PAIR_MATCH" and not pair_ok(row,refs):
                issue("fixed_pair_unresolved",key)
            if key=="INDEPENDENT_SOURCE":
                roots = [s.get("root_id") for s in refs]
                if not all(clean(s) for s in roots) or len({s.strip().casefold() for s in roots})<2:
                    issue("fixed_origin_unverified",key)
        else:
            issue("fixed_state_invalid",key)
    return "records_checked"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("card")
    try:
        import company_consistency
        parser.add_argument("--company-dir",type=Path)
        args=parser.parse_args()
        result = prepare(args.card)
        company=company_consistency.verify(args.company_dir,args.card)
        if company["status"]!="base_only":
            result["company"]=company
            if not company["usable"]:
                result["status"]="company_review_required"
                print(json.dumps(result,ensure_ascii=False,indent=2))
                return 1
            if company.get("pair_id") and company["status"]!="outside_company_cards":
                result["company_pair_id"]=company["pair_id"]
    except (ValueError, OSError, AttributeError, KeyError, TypeError) as exc:
        print(json.dumps({"status":"needs_review","reason":str(exc)},ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
