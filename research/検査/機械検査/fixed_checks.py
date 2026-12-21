"""Research-only fixed checks, bundled with this standalone pack.

The rules live in rules/research_rules.json next to this file and are
verified against rules/manifest.json (SHA-256) on every load.  No file
outside this pack is read.  A missing or altered rules file is an error,
never a silent pass.  The hash detects change; it does not prove who
wrote or approved the rules.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from material_roles import classify

HERE = Path(__file__).resolve().parent
RULES_DIR = HERE / "rules"
BASIC = ("SOURCE_OWNER", "MISSING_OR_UNKNOWN")


def load_rules():
    """Load the bundled research rules, verifying the manifest hash."""
    manifest_path = RULES_DIR / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ValueError(f"同梱ルールのマニフェストが読めません: {exc}") from exc
    rules_name = manifest.get("rules_file")
    if rules_name != "research_rules.json":
        raise ValueError("同梱ルールのマニフェストが想定と違います。配布元へ確認してください。")
    try:
        raw = (RULES_DIR / rules_name).read_bytes()
    except OSError as exc:
        raise ValueError(f"同梱ルールが読めません: {exc}") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != str(manifest.get("rules_sha256", "")).lower():
        raise ValueError(
            "同梱ルールが配布時のハッシュと一致しません。検査は合格にできません。"
            "元の配布物と照合してください。")
    rules = json.loads(raw)
    if rules.get("pack") != "research" or rules.get("version") != manifest.get("version"):
        raise ValueError("同梱ルールの版がマニフェストと一致しません。")
    checks = rules.get("checks")
    cards = rules.get("cards")
    if not isinstance(checks, dict) or not checks or not isinstance(cards, dict) or not cards:
        raise ValueError("同梱ルールに確認項目または業務カードがありません。")
    for card_id, card in cards.items():
        keys = card.get("checks")
        if (not isinstance(keys, list) or not keys or len(set(keys)) != len(keys)
                or any(key not in checks for key in keys)
                or not all(isinstance(checks[key].get("label"), str) and checks[key]["label"].strip()
                           for key in keys)):
            raise ValueError(f"同梱ルールの {card_id} の確認項目が不正です。")
    rules["_sha256"] = digest
    return rules


def prepare(card, rules=None):
    """Return the fixed-check plan for a research card in this pack."""
    rules = rules or load_rules()
    cards = rules["cards"]
    if not isinstance(card, str) or card not in cards:
        raise ValueError(
            "この単体パックで扱えるのは調べもののカード "
            f"{sorted(cards)} だけです。指定を確認してください。")
    entry = cards[card]
    labels = {key: rules["checks"][key]["label"] for key in entry["checks"]}
    return {
        "plan": {"card_id": card, "version": rules["version"],
                 "rules_sha256": rules["_sha256"], "checks": list(entry["checks"])},
        "guide": labels,
        "hold": entry.get("hold_and_handoff", ""),
    }


def clean(value):
    return isinstance(value, str) and value.strip().rstrip("。") not in (
        "", "-", "なし", "済", "確認済み", "確認済", "不明", "問題なし", "問題ありません",
        "該当なし", "対象外", "未確認", "OK", "TODO", "TBD", "確認しました", "資料にありません")


def review(control, request, sources, actions, blocks, issue):
    """Re-derive the plan from the bundled rules and check fixed_results."""
    card = control["card_id"]
    wanted = prepare(card)["plan"]
    if request.get("fixed_plan") != wanted:
        issue("fixed_plan_changed")
    rows = control.get("fixed_results")
    if not isinstance(rows, dict) or set(rows) != set(wanted["checks"]):
        issue("fixed_result_set")
        return "incomplete"
    exclusions = request.get("fixed_exclusions", {})
    if not isinstance(exclusions, dict) or not set(exclusions) <= set(rows):
        issue("fixed_exclusion_invalid")
        return "incomplete"
    for key, row in rows.items():
        if not isinstance(row, dict) or not clean(row.get("finding")):
            issue("fixed_finding_missing", key)
            continue
        state = row.get("status")
        if (key in exclusions) != (state == "outside"):
            issue("fixed_exclusion_invalid", key)
        links = row.get("source_ids", [])
        if (not isinstance(links, list)
                or not all(isinstance(x, str) and x in sources for x in links)
                or len(set(links)) != len(links)):
            issue("fixed_source_invalid", key)
            continue
        refs = [sources[x] for x in links]
        if any(x.get("read") is not True
               or classify(x)["role"] not in ("REFERENCE", "REVIEW_TARGET")
               or not clean(x.get("document")) for x in refs):
            issue("fixed_source_invalid", key)
        if state == "open":
            action = row.get("check_id")
            if (not isinstance(action, str) or action not in actions
                    or action not in request.get("required_checks", [])):
                issue("fixed_handoff_missing", key)
            marker = row.get("notice")
            visible = blocks.get("結論", []) + blocks.get("AIの判断", [])
            if not clean(marker) or not any(marker in line for line in visible) or not re.search(
                    "保留|未確認|不足|見合わ|止め|できません|未確定|不一致|未解決|未計算|差異|確認待ち",
                    marker):
                issue("fixed_notice_missing", key)
        elif state == "outside":
            if key in BASIC or not refs or exclusions.get(key) != row["finding"]:
                issue("fixed_exclusion_invalid", key)
        elif state == "checked":
            if not refs:
                issue("fixed_source_invalid", key)
            if key == "INDEPENDENT_SOURCE":
                roots = [s.get("root_id") for s in refs]
                if (not all(clean(s) for s in roots)
                        or len({s.strip().casefold() for s in roots}) < 2):
                    issue("fixed_origin_unverified", key)
        else:
            issue("fixed_state_invalid", key)
    return "records_checked"


def main():
    parser = argparse.ArgumentParser(
        description="調べもの用固定確認の計画を、同梱ルールから作ります。")
    parser.add_argument("card", help="MR-01（市場調査）または RESEARCH（一般の調べもの）")
    parser.add_argument("--company-dir", type=Path,
                        help="会社専用手順書の照合は単体パックの対象外です。指定すると不合格になります。")
    args = parser.parse_args()
    if args.company_dir is not None:
        print(json.dumps(
            {"status": "not_in_scope_standalone",
             "reason": "会社専用手順書の照合はこの単体パックの対象外です。照合済みとして扱いません。"},
            ensure_ascii=False))
        return 1
    try:
        result = prepare(args.card)
    except (ValueError, OSError, AttributeError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "needs_review", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
