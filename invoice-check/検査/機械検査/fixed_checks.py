"""請求照合専用の固定確認。

同梱の invoice_rules.json（請求照合に必要なルールのみ）を読み、
SHA-256ハッシュが配布時の値と一致することを確かめる。
配布外のファイルには依存しない。ハッシュ不一致・欠落は例外として
呼び出し側で入力不備（終了コード2）にする。例外を握りつぶさない。
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from material_roles import classify

RULES_PATH = Path(__file__).resolve().parent / "invoice_rules.json"
RULES_SHA256 = "619961a18ab0f9a39e1893a42233ceb5012e950757b8746e48047f6621f492db"


def load_rules():
    raw = RULES_PATH.read_bytes()  # 欠落は OSError のまま伝える
    digest = hashlib.sha256(raw).hexdigest()
    if digest != RULES_SHA256:
        raise ValueError(
            "請求照合ルール（invoice_rules.json）が配布時から変わっています。"
            "配布元の原本と照合してください。")
    rules = json.loads(raw.decode("utf-8"))
    if rules.get("pack") != "invoice-check" or not rules.get("fixed_checks"):
        raise ValueError("請求照合ルールの内容が不正です。")
    return rules, digest


def prepare(card):
    rules, digest = load_rules()
    if card in rules.get("out_of_scope_card_ids", []):
        raise ValueError(f"{card} はこの請求照合パックの対象外です。")
    if card not in rules["card_ids"]:
        raise ValueError("業務カードの指定を確認してください（請求照合専用です）。")
    checks = [row["id"] for row in rules["fixed_checks"]]
    return {
        "plan": {"card_id": card, "rules_sha256": digest, "checks": checks},
        "guide": {row["id"]: row["label"] for row in rules["fixed_checks"]},
        "stop_conditions": rules["stop_conditions"],
    }


def _clean(value):
    return isinstance(value, str) and value.strip().rstrip("。") not in (
        "", "-", "なし", "済", "確認済み", "確認済", "不明", "問題なし",
        "問題ありません", "該当なし", "対象外", "未確認", "OK", "TODO", "TBD",
        "確認しました", "資料にありません")


def review(control, request, sources, actions, blocks, issue):
    """着手時の固定確認計画と、提出時の結果記録を照合する。"""
    card = control.get("card_id")
    wanted = prepare(card)["plan"]  # ルール欠落・改変はここで例外（入力不備）
    if request.get("fixed_plan") != wanted:
        issue("fixed_plan_changed")
    rows = control.get("fixed_results")
    if not isinstance(rows, dict) or set(rows) != set(wanted["checks"]):
        issue("fixed_result_set")
        return "incomplete"
    for key, row in rows.items():
        if not isinstance(row, dict) or not _clean(row.get("finding")):
            issue("fixed_finding_missing", key)
            continue
        state = row.get("status")
        links = row.get("source_ids", [])
        if (not isinstance(links, list)
                or not all(isinstance(x, str) and x in sources for x in links)
                or len(set(links)) != len(links)):
            issue("fixed_source_invalid", key)
            continue
        refs = [sources[x] for x in links]
        if any(x.get("read") is not True
               or classify(x)["role"] not in ("REFERENCE", "REVIEW_TARGET")
               or not _clean(x.get("document")) for x in refs):
            issue("fixed_source_invalid", key)
        if state == "open":
            action = row.get("check_id")
            if (not isinstance(action, str) or action not in actions
                    or action not in request.get("required_checks", [])):
                issue("fixed_handoff_missing", key)
            marker = row.get("notice")
            visible = blocks.get("結論", []) + blocks.get("AIの判断", [])
            if not _clean(marker) or not any(marker in line for line in visible):
                issue("fixed_notice_missing", key)
        elif state == "checked":
            if not refs:
                issue("fixed_source_invalid", key)
        else:
            issue("fixed_state_invalid", key)
    return "records_checked"


def main(argv=None):
    parser = argparse.ArgumentParser(description="請求照合の固定確認計画を表示します。")
    parser.add_argument("card", nargs="?", default="invoice-check")
    args = parser.parse_args(argv)
    try:
        result = prepare(args.card)
    except (ValueError, OSError) as error:
        print(json.dumps({"status": "invalid_input", "detail": str(error)},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
