"""Verify that the packaged work catalog and material roles use the same baseline."""
from hashlib import sha256
import json
from pathlib import Path
import sys


def check(raw, review, cards, criteria=None):
    actual = sha256(raw).hexdigest()
    if actual != review["catalog_sha256"].lower():
        raise ValueError("業務カタログの指紋が一致しません。資料用途を割り当てる前に配布元へ確認してください。")
    catalog = json.loads(raw)
    roles = review["roles_by_workflow"]
    work = catalog["workflows"]
    ids = [row["id"] for row in work]
    if len(ids) != len(roles) or set(ids) != set(roles):
        raise ValueError("業務カードと資料用途の対象が一致しません。")
    cards_by_id = {row["id"]: row for row in cards["cards"]}
    if ids != [row["id"] for row in cards["cards"]]:
        raise ValueError("カタログと業務カードの対象または順番が一致しません。")
    for row in work:
        mapped = roles[row["id"]]
        if not isinstance(mapped, str) or len(row["required_context"]) != len(mapped) or set(mapped) - review["codes"].keys():
            raise ValueError(f"{row['id']} の資料と用途の件数・記号を確認してください。")
        card = cards_by_id[row["id"]]
        if (row["steps"] != [step["text"] for step in card["steps"]]
                or row["stop_when"] != card["stop_when_active_in_existing_card"]):
            raise ValueError(f"{row['id']} の工程または停止条件が一致しません。")
        for field in ("industry","title","ai_can","ai_cannot","human_final","risk_max","source_status"):
            if card[field]!=row[field]:
                raise ValueError(f"{row['id']} の {field} が一致しません。")
        if card["position"]!=row["primary_position"] or card["scope"]["workflow_id"]!=row["id"]:
            raise ValueError(f"{row['id']} の担当・対象が一致しません。")
        materials=card["required_materials"]
        labels=row["required_context"]
        changes=review.get("explicit_workflow_corrections",{}).get(row["id"],{})
        extra=changes.get("additional_materials",[])
        if len(materials)!=len(labels)+len(extra) or len({m["id"] for m in materials})!=len(materials):
            raise ValueError(f"{row['id']} の資料数または識別子が一致しません。")
        for label,code,m in zip(labels,mapped,materials):
            if m["original_label"]!=label or m["role"]!=review["codes"][code]:
                raise ValueError(f"{row['id']} の資料名または用途が一致しません。")
        for expected,m in zip(extra,materials[len(labels):]):
            if any(expected[k]!=m[k] for k in ("id","label","role","required")):
                raise ValueError(f"{row['id']} の追加資料が一致しません。")
        for key,allowed_roles in (("input_material_ids",{"REFERENCE","REVIEW_TARGET","WORK_CONTEXT"}),
                          ("output_material_ids",{"CURRENT_OUTPUT"}),
                          ("unresolved_material_ids",{"ROLE_UNRESOLVED"})):
            actual_ids=[m["id"] for m in materials if m["role"] in allowed_roles and
                        (key!="input_material_ids" or m["required"])]
            if card[key]!=actual_ids:
                raise ValueError(f"{row['id']} の {key} が資料と一致しません。")
    if criteria is not None:
        rules=criteria["workflow_cards"]
        if set(rules)!=set(ids)|{"OH-01","TM-01","MR-01"}:
            raise ValueError("業務別判断基準の対象が一致しません。")
        for key,item in rules.items():
            if key in cards_by_id and item["title"]!=cards_by_id[key]["title"]:
                raise ValueError(f"{key} の判断基準の表題が一致しません。")
            if not all(isinstance(item[k],str) and item[k].strip() for k in ("first_evidence","hold_and_handoff")):
                raise ValueError(f"{key} の判断基準に不足があります。")
    return {"status": "catalog_matches", "workflow_count": len(ids),
            "unresolved_role_count": sum(value.count("N") for value in roles.values()),
            "distribution_sha256": actual, "source_sha256": review.get("source_catalog_sha256")}


def main():
    import argparse,company_consistency
    parser=argparse.ArgumentParser()
    parser.add_argument("--company-dir",type=Path)
    parser.add_argument("--card")
    args=parser.parse_args()
    package = Path(__file__).resolve().parents[1]
    config = package / "業務本体/config"
    try:
        import fixed_checks
        data = fixed_checks.load()
        for key in data[3]:
            fixed_checks.prepare(key, data)
        result = check((config / "workflow_catalog.json").read_bytes(),
                       json.loads((config / "material_role_review.json").read_bytes()),
                       json.loads((config / "workflow_cards.json").read_bytes()),
                       json.loads((package / "業務別判断基準.json").read_bytes()))
        result.update(fixed_task_count=len(data[0]), mapped_card_count=len(data[2]))
        if args.card and args.card not in data[3]:
            raise ValueError("対象の業務を確認してください。")
        company=company_consistency.verify(args.company_dir,args.card)
        result["company"]=company
        if not company["usable"]:
            result["status"]="needs_review"
            sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,indent=2)+"\n").encode())
            sys.exit(1)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        sys.stdout.buffer.write((json.dumps({"status": "needs_review", "reason": str(error)}, ensure_ascii=False) + "\n").encode())
        sys.exit(1)
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
