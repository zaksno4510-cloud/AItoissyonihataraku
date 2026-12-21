#!/usr/bin/env python3
"""会議の後処理：提案→検査→人間承認→新台帳→再集計。

標準ライブラリのみ。合格0／不合格1／入力不備2。
形式検査は発言の真偽、引用の原文一致、承認者本人性を証明しない。
"""
import argparse
import copy
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "1.0"
KINDS = {"decision", "task", "question"}
STATES = {"draft", "open", "in_progress", "blocked", "done", "cancelled"}
SOURCE_TYPES = {"transcript", "summary", "memo"}
# 状態遷移。同じ状態のまま他項目だけ変えるのは可。
TRANSITIONS = {
    "draft": {"open", "cancelled"},
    "open": {"in_progress", "blocked", "done", "cancelled"},
    "in_progress": {"open", "blocked", "done", "cancelled"},
    "blocked": {"open", "in_progress", "cancelled"},
    "done": {"open"},
    "cancelled": set(),
}
# 種別変更。決定は後から書き換えず、取消＋新規作成で履歴を残す。
KIND_TRANSITIONS = {
    "question": {"task", "decision"},
    "task": {"question"},
    "decision": set(),
}
VALUE_KEYS = {"kind", "text", "owner", "deadline", "status"}


class InputError(Exception):
    """入力不備（終了コード2）。"""


def is_nonempty_str(v):
    return isinstance(v, str) and bool(v.strip())


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise InputError(f"ファイルがありません: {path}")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise InputError(f"JSONとして読めません: {path}")


def ensure_new_output(output, inputs=()):
    out = Path(output)
    if out.exists():
        raise ValueError(f"既存ファイルを上書きしません: {output}")
    for p in inputs:
        if Path(p).resolve() == out.resolve():
            raise ValueError("入力ファイルと同じ場所には出力しません")


def write_new(path, obj):
    ensure_new_output(path)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    if tmp.exists():
        raise ValueError(f"一時ファイルが既にあります: {tmp}")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def write_new_text(path, text):
    ensure_new_output(path)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    if tmp.exists():
        raise ValueError(f"一時ファイルが既にあります: {tmp}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def empty_ledger():
    return {"schema_version": SCHEMA, "revision": 0, "items": {}, "events": [],
            "processed_proposals": {}}


def check_values(values, operation, pre, errors):
    if not isinstance(values, dict) or not values:
        errors.append(pre + ": valuesは空でないオブジェクトが必要です")
        return
    extra = set(values) - VALUE_KEYS
    if extra:
        errors.append(pre + ": valuesに余分なキーがあります: " + ",".join(sorted(extra)))
    if operation == "create":
        if values.get("kind") not in KINDS:
            errors.append(pre + ": kindが不正です（decision/task/question）")
        if not is_nonempty_str(values.get("text")):
            errors.append(pre + ": textが必要です")
        if values.get("status", "draft") != "draft":
            errors.append(pre + ": 新規項目はdraftから開始してください")
    if "text" in values and not is_nonempty_str(values["text"]):
        errors.append(pre + ": textは空でない文字列が必要です")
    for key in ("owner", "deadline"):
        if key in values and values[key] is not None and not is_nonempty_str(values[key]):
            errors.append(pre + f": {key}はnullか空でない文字列が必要です")
    if "status" in values and values["status"] not in STATES:
        errors.append(pre + ": statusが不正です")
    if "kind" in values and values["kind"] not in KINDS:
        errors.append(pre + ": kindが不正です")


def check_proposal(p):
    errors = []
    if not isinstance(p, dict):
        return ["提案はオブジェクト形式が必要です"]
    extra = set(p) - {"proposal_id", "meeting", "changes"}
    if extra:
        errors.append("余分なキーがあります: " + ",".join(sorted(extra)))
    if not is_nonempty_str(p.get("proposal_id")):
        errors.append("proposal_idが必要です")
    m = p.get("meeting")
    if not isinstance(m, dict):
        errors.append("meetingが必要です")
        m = {}
    else:
        extra = set(m) - {"id", "source_id", "source_type"}
        if extra:
            errors.append("meetingに余分なキーがあります: " + ",".join(sorted(extra)))
        for k in ("id", "source_id"):
            if not is_nonempty_str(m.get(k)):
                errors.append(f"meeting.{k}が必要です")
        if m.get("source_type") not in SOURCE_TYPES:
            errors.append("meeting.source_typeはtranscript/summary/memoのいずれかが必要です")
    changes = p.get("changes")
    if not isinstance(changes, list) or not changes:
        return errors + ["changesは空でない配列が必要です"]
    change_ids, item_ids = set(), set()
    for n, c in enumerate(changes):
        pre = f"changes[{n}]"
        if not isinstance(c, dict):
            errors.append(pre + "はオブジェクト形式が必要です")
            continue
        extra = set(c) - {"change_id", "operation", "item_id", "reason", "evidence",
                          "values", "expected_revision"}
        if extra:
            errors.append(pre + ": 余分なキーがあります: " + ",".join(sorted(extra)))
        cid = c.get("change_id")
        if not is_nonempty_str(cid):
            errors.append(pre + ": change_idが必要です")
        elif cid in change_ids:
            errors.append(pre + ": change_idが重複しています")
        else:
            change_ids.add(cid)
        iid = c.get("item_id")
        if not is_nonempty_str(iid):
            errors.append(pre + ": item_idが必要です")
        elif iid in item_ids:
            errors.append(pre + ": 同じproposal内でitem_idが重複しています"
                          "（1項目につき1変更に分けてください）")
        else:
            item_ids.add(iid)
        op = c.get("operation")
        if op not in ("create", "update"):
            errors.append(pre + ": operationはcreate/updateが必要です")
        if not is_nonempty_str(c.get("reason")):
            errors.append(pre + ": reason（変更理由）が必要です")
        if op == "update" and not is_int(c.get("expected_revision")):
            errors.append(pre + ": updateにはexpected_revision（整数）が必要です")
        if op == "create" and "expected_revision" in c:
            errors.append(pre + ": createにexpected_revisionは付けられません")
        ev = c.get("evidence")
        if not isinstance(ev, list) or not ev:
            errors.append(pre + ": evidence（根拠）が1件以上必要です")
        else:
            for e in ev:
                if not isinstance(e, dict) or set(e) - {"source_id", "locator", "quote"} \
                        or not all(is_nonempty_str(e.get(k))
                                   for k in ("source_id", "locator", "quote")):
                    errors.append(pre + ": evidenceにはsource_id/locator/quote"
                                  "（空でない文字列）だけが必要です")
        if op in ("create", "update"):
            check_values(c.get("values"), op, pre, errors)
    return errors


def check_ledger(ledger):
    errors = []
    if not isinstance(ledger, dict):
        return ["台帳はオブジェクト形式が必要です"]
    if ledger.get("schema_version") != SCHEMA:
        errors.append("台帳のschema_versionが一致しません")
    if not is_int(ledger.get("revision")) or ledger.get("revision", -1) < 0:
        errors.append("台帳のrevisionが不正です")
    if not isinstance(ledger.get("items"), dict):
        errors.append("台帳のitemsが不正です")
    else:
        for iid, item in ledger["items"].items():
            if not isinstance(item, dict) or item.get("id") != iid \
                    or item.get("kind") not in KINDS \
                    or item.get("status") not in STATES \
                    or not is_nonempty_str(item.get("text")) \
                    or not is_int(item.get("revision")) \
                    or not isinstance(item.get("evidence"), list):
                errors.append(f"台帳の項目 {iid} が不正です")
            for key in ("owner", "deadline"):
                v = item.get(key) if isinstance(item, dict) else None
                if v is not None and not is_nonempty_str(v):
                    errors.append(f"台帳の項目 {iid} の{key}が不正です")
    if not isinstance(ledger.get("events"), list):
        errors.append("台帳のeventsが不正です")
    if not isinstance(ledger.get("processed_proposals"), dict):
        errors.append("台帳のprocessed_proposalsが不正です")
    return errors


def plan(ledger, proposal):
    errors = check_proposal(proposal) + check_ledger(ledger)
    if errors:
        return {"errors": errors, "changes": []}
    if proposal["proposal_id"] in ledger["processed_proposals"]:
        return {"errors": ["このproposal_idは処理済みです（再実行禁止。"
                           "未承認分はcarryoverで新しい提案に切り出してください）"],
                "changes": []}
    summary = proposal["meeting"]["source_type"] == "summary"
    result = []
    for c in proposal["changes"]:
        item = ledger["items"].get(c["item_id"])
        op, vals, issues = c["operation"], c["values"], []
        if op == "create" and item is not None:
            issues.append("既存IDのため新規作成できません")
        if op == "update" and item is None:
            issues.append("更新対象のIDが台帳にありません")
        if op == "update" and item is not None:
            if c["expected_revision"] != item["revision"]:
                issues.append("版不一致（expected_revisionが現在のrevisionと違います）")
            if all(item.get(k) == v for k, v in vals.items()):
                issues.append("変更がありません")
            if "status" in vals and vals["status"] != item["status"] \
                    and vals["status"] not in TRANSITIONS[item["status"]]:
                issues.append(f"状態遷移 {item['status']}→{vals['status']} は認めていません")
            if "kind" in vals and vals["kind"] != item["kind"] \
                    and vals["kind"] not in KIND_TRANSITIONS[item["kind"]]:
                issues.append(f"種別変更 {item['kind']}→{vals['kind']} は認めていません"
                              "（取消＋新規作成で履歴を残してください）")
        # 要約だけを根拠に「決定」を確定しない
        becomes_decision = (op == "create" and vals.get("kind") == "decision") or \
            (op == "update" and vals.get("kind") == "decision"
             and (item is None or item["kind"] != "decision"))
        if summary and becomes_decision:
            issues.append("要約由来のため決定として確定できません"
                          "（questionとして記録し、原資料で確認してください）")
        if any(e["source_id"] != proposal["meeting"]["source_id"] for e in c["evidence"]):
            issues.append("会議資料IDと根拠のsource_idが一致しません")
        result.append({"change_id": c["change_id"], "item_id": c["item_id"],
                       "operation": op, "eligible": not issues, "issues": issues,
                       "before": copy.deepcopy(item), "after_values": copy.deepcopy(vals)})
    return {"proposal_id": proposal["proposal_id"], "base_revision": ledger["revision"],
            "changes": result, "errors": []}


def check_approval(approvals, proposal, ledger):
    if not isinstance(approvals, dict) \
            or set(approvals) - {"proposal_id", "ledger_revision", "approved_change_ids"}:
        raise ValueError("承認書の形式が不正です")
    if approvals.get("proposal_id") != proposal["proposal_id"] \
            or not is_int(approvals.get("ledger_revision")) \
            or approvals["ledger_revision"] != ledger["revision"]:
        raise ValueError("承認書の提案IDまたは台帳版が一致しません")
    approved = approvals.get("approved_change_ids")
    if not isinstance(approved, list) or not approved \
            or len(approved) != len(set(approved)) \
            or any(not is_nonempty_str(x) for x in approved):
        raise ValueError("approved_change_idsは空でない一意な文字列配列が必要です")
    return approved


def apply_changes(ledger, proposal, approvals, actor):
    if not is_nonempty_str(actor):
        raise ValueError("承認者の識別子（--actor）が必要です")
    preview = plan(ledger, proposal)
    if preview["errors"]:
        raise ValueError("; ".join(preview["errors"]))
    approved = check_approval(approvals, proposal, ledger)
    by_id = {c["change_id"]: c for c in proposal["changes"]}
    eligible = {x["change_id"]: x["eligible"] for x in preview["changes"]}
    for cid in approved:
        if cid not in by_id:
            raise ValueError("存在しない変更を承認しています: " + cid)
        if not eligible[cid]:
            raise ValueError("検査で不合格の変更は適用できません: " + cid)
    out = copy.deepcopy(ledger)
    for cid in approved:
        c = by_id[cid]
        item_id, vals = c["item_id"], c["values"]
        old = copy.deepcopy(out["items"].get(item_id))
        if c["operation"] == "create":
            new = {"id": item_id, "kind": vals["kind"], "text": vals["text"],
                   "owner": vals.get("owner"), "deadline": vals.get("deadline"),
                   "status": "draft", "revision": 1,
                   "evidence": copy.deepcopy(c["evidence"])}
        else:
            new = copy.deepcopy(old)
            new.update(vals)
            new["revision"] += 1
            new["evidence"] = old["evidence"] + copy.deepcopy(c["evidence"])
        out["items"][item_id] = new
        out["events"].append({
            "event_id": len(out["events"]) + 1, "timestamp_utc": now(), "actor": actor,
            "proposal_id": proposal["proposal_id"], "change_id": cid,
            "meeting_id": proposal["meeting"]["id"], "reason": c["reason"],
            "before": old, "after": copy.deepcopy(new)})
    out["revision"] += 1
    unapproved = [c["change_id"] for c in proposal["changes"]
                  if c["change_id"] not in approved]
    out["processed_proposals"][proposal["proposal_id"]] = {
        "approved_change_ids": approved,
        "unapproved_change_ids": unapproved,
        "timestamp_utc": now(), "actor": actor,
        "proposal_hash": digest(proposal),
        "approval_identity_verified": False,
    }
    return out


def carryover(ledger, proposal, new_proposal_id):
    """部分承認で残った変更を、新しいproposal_idの提案に切り出す。"""
    if not is_nonempty_str(new_proposal_id):
        raise ValueError("新しいproposal_idが必要です")
    errors = check_proposal(proposal) + check_ledger(ledger)
    if errors:
        raise ValueError("; ".join(errors))
    record = ledger["processed_proposals"].get(proposal["proposal_id"])
    if record is None:
        raise ValueError("この提案はまだ適用されていません（先にapplyしてください）")
    if digest(proposal) != record.get("proposal_hash"):
        raise ValueError("提案の内容が適用時と違います")
    if new_proposal_id in ledger["processed_proposals"] \
            or new_proposal_id == proposal["proposal_id"]:
        raise ValueError("新しいproposal_idが処理済みです")
    remaining = set(record.get("unapproved_change_ids", []))
    changes = [copy.deepcopy(c) for c in proposal["changes"]
               if c["change_id"] in remaining]
    if not changes:
        raise ValueError("未承認の変更は残っていません")
    # updateのexpected_revisionは、適用後の台帳の版に合わせ直す必要がある。
    # ここでは推測で書き換えず、そのまま切り出す（previewで版不一致として止まる）。
    return {"proposal_id": new_proposal_id,
            "meeting": copy.deepcopy(proposal["meeting"]), "changes": changes}


def report(ledger):
    errors = check_ledger(ledger)
    if errors:
        raise ValueError("; ".join(errors))
    items = list(ledger["items"].values())
    active = [x for x in items if x["status"] not in ("done", "cancelled")]
    by_status = {s: sum(x["status"] == s for x in items) for s in sorted(STATES)}
    missing = [x for x in active if x["kind"] == "task"
               and (not x.get("owner") or not x.get("deadline"))]
    questions = [x for x in active if x["kind"] == "question"]
    lines = ["# 会議業務台帳 再集計", "",
             f"台帳版: {ledger['revision']} / 全件: {len(items)} / 未完了: {len(active)}",
             "", "## 状態別件数"]
    lines += [f"- {s}: {n}" for s, n in by_status.items()]
    lines += ["", f"## 担当・期限の未設定（{len(missing)}件）"]
    lines += [f"- {x['id']}: {x['text']} / 担当: {x.get('owner') or '未設定'}"
              f" / 期限: {x.get('deadline') or '未設定'}"
              for x in sorted(missing, key=lambda x: x["id"])]
    lines += ["", f"## 未確認の質問（{len(questions)}件）"]
    lines += [f"- {x['id']}: {x['text']}"
              for x in sorted(questions, key=lambda x: x["id"])]
    lines += ["", "## 未完了案件"]
    lines += [f"- {x['id']} [{x['kind']}/{x['status']}] {x['text']}"
              f" / 担当: {x.get('owner') or '未設定'}"
              f" / 期限: {x.get('deadline') or '未設定'}"
              for x in sorted(active, key=lambda x: x["id"])]
    lines += ["", "※ 期限は原文を保持し、自動的な日付解釈・期限超過判定は行いません。",
              "※ 承認者の本人性・引用の原文一致は、この再集計では証明されません。"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="会議の後処理 台帳管理")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="空の台帳を作る（既存ファイルは上書きしない）")
    p.add_argument("ledger")
    p = sub.add_parser("check", help="提案JSONの構造検査")
    p.add_argument("proposal")
    p = sub.add_parser("preview", help="適用せず差分と可否を出す")
    p.add_argument("ledger"); p.add_argument("proposal"); p.add_argument("output")
    p = sub.add_parser("apply", help="承認済み変更だけを新しい台帳に適用する")
    p.add_argument("ledger"); p.add_argument("proposal")
    p.add_argument("approvals"); p.add_argument("output")
    p.add_argument("--actor", required=True)
    p = sub.add_parser("carryover", help="部分承認で残った変更を新しい提案に切り出す")
    p.add_argument("ledger"); p.add_argument("proposal"); p.add_argument("output")
    p.add_argument("--new-proposal-id", required=True)
    p = sub.add_parser("report", help="台帳から再集計する")
    p.add_argument("ledger"); p.add_argument("output")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            ensure_new_output(a.ledger)
            write_new(a.ledger, empty_ledger())
            print("初期台帳を作成しました")
        elif a.cmd == "check":
            errors = check_proposal(read_json(a.proposal))
            print("\n".join(errors) if errors else "構造検査OK（内容の真偽は未検証）")
            return 1 if errors else 0
        elif a.cmd == "preview":
            ensure_new_output(a.output, [a.ledger, a.proposal])
            r = plan(read_json(a.ledger), read_json(a.proposal))
            write_new(a.output, r)
            bad = [x for x in r["changes"] if not x["eligible"]]
            if r["errors"]:
                print("不合格: " + "; ".join(r["errors"]))
                return 1
            if bad:
                print(f"適用不可の変更が{len(bad)}件あります（詳細は出力ファイル）")
                return 1
            print("全変更が適用可能です（まだ適用していません）")
        elif a.cmd == "apply":
            ensure_new_output(a.output, [a.ledger, a.proposal, a.approvals])
            out = apply_changes(read_json(a.ledger), read_json(a.proposal),
                                read_json(a.approvals), a.actor)
            write_new(a.output, out)
            print("承認済み変更のみ新しい台帳に適用しました")
        elif a.cmd == "carryover":
            ensure_new_output(a.output, [a.ledger, a.proposal])
            out = carryover(read_json(a.ledger), read_json(a.proposal),
                            a.new_proposal_id)
            write_new(a.output, out)
            print(f"未承認の変更{len(out['changes'])}件を新しい提案に切り出しました")
        elif a.cmd == "report":
            ensure_new_output(a.output, [a.ledger])
            write_new_text(a.output, report(read_json(a.ledger)))
            print("再集計レポートを作成しました")
    except InputError as e:
        print("入力不備:", e, file=sys.stderr)
        return 2
    except ValueError as e:
        print("不合格:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
