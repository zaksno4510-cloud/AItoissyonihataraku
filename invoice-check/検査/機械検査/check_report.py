"""請求照合報告の機械検査（単体配布用）。

正式な提出検査は --submission request.json を付けた実行だけ。
--work-report 単独は旧記録との比較・構造確認用であり、正式検査ではない
（出力の check_scope と submission_checks_passed で明示する）。

同梱の invoice_rules.json（請求照合専用ルール）のハッシュを照合し、
配布外のファイルには依存しない。市場調査など他業務の検査は含まない。
結論中の数値は、事前に登録された数値記録と照合し、未登録の数値が
あれば不合格にする。承認記録のハッシュは内容変更の検出であり、
承認者本人の証明ではない。支払い・外部送信の許可は与えない。
"""
import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
from unicodedata import normalize

from material_roles import classify, filled
from report_numbers import verify_numbers
from submission import (NOTICE, check_authority, check_handoff_rows,
                        check_intake_records, check_repeated_explanation,
                        check_submission, draft_notice_issues)
import arithmetic
import fixed_checks
import outcome_check

SECTION = re.compile(
    r"^\s*(?:>\s*)?(?:#{1,6}\s*)?\*\*(結論|技術面の確認|AIの判断(?:と根拠)?|対応した内容(?:・計算方法)?|AIが間違いやすいところ|次にお願いすること|出典)\*\*(.*)$")
PLAIN_SECTION = re.compile(
    r"^\s*#{1,6}\s+(結論|技術面の確認|AIの判断(?:と根拠)?|対応した内容(?:・計算方法)?|AIが間違いやすいところ|次にお願いすること|出典)\s*$")
LINK = re.compile(r"\[([^\]\n]+)\]\(\s*(?:<([^>\n]+)>|([^\s)\n]+))\s*\)")
INTERNAL_REPORT_TEXT = re.compile(
    r"(?<![A-Za-z0-9_])(?:check_(?:report|invoice|evidence|purpose|requirements)\.py|"
    r"arithmetic\.py|outcome_check\.py|fixed_checks\.py|material_roles\.py|"
    r"report_numbers\.py|submission\.py|verify_catalog\.py|work_scope\.py|"
    r"invoice_rules\.json|fixed_(?:plan|result|finding|source|handoff|notice|state)[a-z_]*|"
    r"unregistered_number_in_conclusion|invoice_check_[a-z_]+|approval_record[a-z_]*|"
    r"work_scope_[a-z_]+|submission_checks_passed|structural_checks_passed|"
    r"needs_review|invalid_input|MR-01|G-W03|market_[a-z_]+)"
    r"(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_-])--(?:audit-draft|submission|work-report|display-only|technical-details)(?![A-Za-z0-9_])"
    r"|(?:終了コード|exit code)\s*[:：=]?\s*[012]\b",
    re.IGNORECASE)


def sections(markdown, heading_names=None, *, keep_rows=False):
    text = re.sub(
        r"<!--[\s\S]*?-->|^[ \t]*(?:\x60{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*(?:\x60{3,}|~{3,})[^\n]*(?:\n|$)",
        "", markdown, flags=re.M)
    result = {}
    active = None
    for line in text.splitlines():
        heading = SECTION.match(line) or PLAIN_SECTION.match(line)
        if heading:
            active = heading.group(1).replace("AIの判断と根拠", "AIの判断")
            if heading_names is not None:
                heading_names.append(active)
            result.setdefault(active, []).append(
                heading.group(2).strip() if heading.lastindex == 2 else "")
        elif active and re.match(r"^\s*(?:>\s*)?#{1,6}\s+", line):
            active = None
        elif active:
            result[active].append(line)
    return {name: ([x for x in lines if x.strip()] if keep_rows
                   else visible_entries(lines))
            for name, lines in result.items()}


def visible_entries(lines):
    entries, paragraph = [], []
    for line in [*lines, ""]:
        boundary = (not line.strip()
                    or re.match(r"^\s*(?:>\s*)?(?:[-+*]\s+|\d+[.)]\s+|\|)", line))
        if boundary and paragraph:
            entries.append(" ".join(paragraph))
            paragraph = []
        if line.strip():
            paragraph.append(line.strip())
    return entries


def compact(value):
    return re.sub(r"[\s*]+", "", value)


def has_all(line, tokens):
    return all(filled(token) and compact(token) in compact(line) for token in tokens)


def actual_link(text, expected):
    return any((angle or bare) == expected for _, angle, bare in LINK.findall(text))


def index(rows):
    if not isinstance(rows, list):
        raise ValueError("Expected a list")
    result = {}
    for record in rows:
        if not isinstance(record, dict):
            raise ValueError("Every record must be an object")
        key = record.get("id")
        if not filled(key) or key in result:
            raise ValueError("Every record must have a distinct id")
        result[key] = record
    return result


def display_issues(control, markdown):
    references = control.get("user_reference_ids", [])
    if (not isinstance(references, list)
            or not all(isinstance(value, str) for value in references)):
        raise ValueError("user_reference_ids must be a list of strings")
    allowed = {normalize("NFKC", value).strip().upper() for value in references}
    text = re.sub(r"<!--[\s\S]*?-->", lambda m: "\n" * m[0].count("\n"), markdown)
    issues = []
    for number, line in enumerate(text.splitlines(), 1):
        visible = normalize("NFKC", LINK.sub(r"\1", line))
        if INTERNAL_REPORT_TEXT.search(visible):
            # 利用者が指定した実在の資料番号だけは許可する。
            if visible.strip().upper() in allowed:
                continue
            issues.append({"code": "internal_inspection_details_visible",
                           "id": f"line {number}"})
    return issues


# ---------- 結論中の未登録数値 ----------
_NUMBER = re.compile(
    r"(?<![\d,.A-Za-z_-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(億|万|千)?(円|%|件|明細|点|個|台|枚|本|箱|回|社|名|人|日|時間|分|秒)?"
    r"(?![\dA-Za-z_-])")
_MULTIPLIER = {"億": Decimal(100000000), "万": Decimal(10000), "千": Decimal(1000)}


def extract_numbers(text):
    """日付・時刻・識別子（請求番号など）を除いた数値を正規化して返す。"""
    if not isinstance(text, str):
        return []
    s = normalize("NFKC", text)
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", " ", s)
    s = re.sub(r"\d{4}年\d{1,2}月\d{1,2}日", " ", s)
    s = re.sub(r"\d{1,2}月\d{1,2}日", " ", s)
    s = re.sub(r"\d{1,2}:\d{2}(?::\d{2})?", " ", s)
    # INV-2026-001 のような英字とハイフンを含む識別子は数値として扱わない。
    s = re.sub(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+", " ", s)
    values = []
    for match in _NUMBER.finditer(s):
        try:
            value = Decimal(match[1].replace(",", ""))
        except InvalidOperation:
            continue
        if match[2]:
            value *= _MULTIPLIER[match[2]]
        values.append(value)
    return values


def registered_numbers(control):
    values = set()
    for record in control.get("number_records") or []:
        if isinstance(record, dict):
            for key in ("result", "formula"):
                values.update(extract_numbers(record.get(key)))
    extra = control.get("registered_numbers", [])
    if extra is None:
        extra = []
    if not isinstance(extra, list):
        raise ValueError("registered_numbers must be a list")
    for item in extra:
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            values.add(Decimal(str(item)))
        elif isinstance(item, str):
            values.update(extract_numbers(item))
        else:
            raise ValueError("registered_numbers must contain numbers or strings")
    invoice_check = control.get("invoice_check")
    if isinstance(invoice_check, dict):
        summary = invoice_check.get("summary")
        if isinstance(summary, dict):
            for key in ("computed_subtotal_excl_tax", "computed_total_incl_tax"):
                values.update(extract_numbers(summary.get(key)))
            for row in summary.get("computed_tax_by_category") or []:
                if isinstance(row, dict):
                    values.update(extract_numbers(row.get("tax_amount")))
                    values.update(extract_numbers(row.get("taxable_amount")))
    return values


def check_conclusion_numbers(control, blocks, issue):
    """結論に、事前登録されていない数値があれば不合格にする。"""
    registered = registered_numbers(control)
    for line in blocks.get("結論", []):
        for value in extract_numbers(line):
            if value not in registered:
                issue("unregistered_number_in_conclusion", str(value))


# ---------- 承認記録と照合器結果（正式提出検査） ----------
_HASH = re.compile(r"^(?:sha256:)?[0-9a-fA-F]{64}$")


def check_approvals(request, rules, issue):
    """目的・作業・成果物・外部操作の承認を別記録として要求する。

    ハッシュは承認対象の変更検出であり、承認者本人の証明ではない。
    外部操作の承認記録があっても、この検査は操作を許可しない。
    """
    approvals = request.get("approvals")
    if not isinstance(approvals, list) or not approvals:
        issue("approval_records_missing")
        return []
    kinds = []
    for row in approvals:
        if not isinstance(row, dict):
            raise ValueError("approvals must contain objects")
        kind = row.get("kind")
        if kind not in rules["approval_kinds"]:
            raise ValueError("Unknown approval kind")
        if kind in kinds:
            issue("approval_record_duplicate", kind)
        kinds.append(kind)
        for key in ("approver", "utterance_ref", "approved_at", "scope"):
            if not filled(row.get(key)):
                issue("approval_record_incomplete", f"{kind}/{key}")
        subject = row.get("subject_sha256")
        if not isinstance(subject, str) or not _HASH.match(subject.strip()):
            issue("approval_record_incomplete", f"{kind}/subject_sha256")
        if row.get("case_id") != request.get("case_id"):
            issue("approval_case_mismatch", kind)
    for kind in rules["required_approval_kinds_for_submission"]:
        if kind not in kinds:
            issue("approval_record_missing", kind)
    return kinds


def check_invoice_record(control, blocks, issue):
    """請求照合器の実行記録が提出記録に含まれているかを見る。"""
    record = control.get("invoice_check")
    if not isinstance(record, dict):
        issue("invoice_check_missing")
        return None
    status = record.get("status")
    if status not in ("pass", "fail"):
        issue("invoice_check_invalid")
        return None
    digest = record.get("input_sha256")
    if not isinstance(digest, str) or not _HASH.match(digest.strip()):
        issue("invoice_check_invalid", "input_sha256")
    for key in ("issue_count", "warning_count"):
        if type(record.get(key)) is not int or record[key] < 0:
            issue("invoice_check_invalid", key)
    if status == "pass" and record.get("issue_count") not in (0, None):
        issue("invoice_check_invalid", "issue_count")
    if status == "fail":
        conclusion = "".join(blocks.get("結論", []))
        if not re.search(r"保留|未確認|不一致|止め|停止|確認待ち", conclusion):
            issue("invoice_check_fail_not_reflected")
        if not control.get("required_checks"):
            issue("invoice_check_fail_without_handoff")
    return status


def check_requirements_mandatory(request, issue):
    """要件確認を省略できる経路をなくす（請求照合では必須）。"""
    record = request.get("requirements_review")
    ids = request.get("report_work_ids")
    if not isinstance(record, dict) or not isinstance(ids, list) or not ids:
        issue("work_scope_missing")
        return
    if record.get("purpose_required") is not True or "purpose_review" not in record:
        issue("purpose_review_required")
    work = record.get("work")
    if isinstance(work, list):
        by_id = {row.get("id"): row for row in work if isinstance(row, dict)}
        for work_id in ids:
            row = by_id.get(work_id)
            if row is None:
                issue("work_scope_missing", str(work_id))
            elif not isinstance(row.get("basis_revisions"), dict) or not row["basis_revisions"]:
                issue("basis_revisions_missing", str(work_id))
    from work_scope import check_delivery
    check_delivery(request, issue)


def verify(control, markdown, *, technical_details=False, work_report=False,
           submission=None):
    if not isinstance(control, dict):
        raise ValueError("control must be an object")
    headings = []
    blocks = sections(markdown, headings)
    if submission is not None:
        work_report = True
    issues = [] if technical_details else display_issues(control, markdown)

    def issue(code, identifier=None):
        issues.append({"code": code,
                       **({"id": identifier} if identifier else {})})

    sources = index(control["sources"])
    claims = index(control["decisions"])
    checks = index(control["required_checks"])
    if not filled(control.get("card_id")):
        raise ValueError("card_id is required")
    # 請求照合専用ルールを読み、ハッシュを照合する（欠落・改変は入力不備）。
    rules, rules_digest = fixed_checks.load_rules()
    if control["card_id"] in rules.get("out_of_scope_card_ids", []):
        raise ValueError(f"{control['card_id']} はこの請求照合パックの対象外です。")
    if control["card_id"] not in rules["card_ids"]:
        raise ValueError("card_id は請求照合専用の指定でなければなりません。")

    for key in ("AIの判断", "AIが間違いやすいところ"):
        if not any(filled(line) for line in blocks.get(key, [])):
            issue("required_section_missing", key)
    if not claims:
        issue("decision_inventory_missing")

    technical_required = control.get("technical_review_required", False)
    if not isinstance(technical_required, bool):
        raise ValueError("technical_review_required must be a boolean")
    technical_claims = [c for c in claims.values()
                        if c.get("section") == "技術面の確認"]
    if technical_required and not technical_claims:
        issue("required_technical_inventory_missing")
    if (technical_required or technical_claims) and not blocks.get("技術面の確認"):
        issue("required_section_missing", "技術面の確認")

    decisions = blocks.get("AIの判断", [])
    for identifier, claim in claims.items():
        anchors = claim["anchors"]
        if not isinstance(anchors, list) or not anchors:
            issue("decision_anchor_missing", identifier)
            continue
        section = claim.get("section", "AIの判断")
        if section == "AIの判断":
            body = decisions
        elif section == "結論":
            body = blocks.get("結論", [])
        elif section == "対応した内容":
            body = (blocks.get("対応した内容", [])
                    + blocks.get("対応した内容・計算方法", []))
        elif section == "技術面の確認":
            body = blocks.get("技術面の確認", [])
        else:
            raise ValueError("Unsupported decision section")
        related = [line for line in body if has_all(line, anchors)]
        if len(related) != 1:
            issue("decision_missing_or_ambiguous", identifier)
            continue
        row = related[0]
        state = claim["basis"]
        if state == "unverified":
            if "未確認" not in row:
                issue("unverified_not_visible", identifier)
            continue
        if state == "task_only":
            if (not filled(claim.get("task_description"))
                    or not has_all(row, [claim["task_description"]])):
                issue("task_basis_not_visible", identifier)
            continue
        if (state != "sources" or not isinstance(claim.get("source_ids"), list)
                or not claim["source_ids"]):
            issue("decision_evidence_missing", identifier)
            continue
        for source_id in claim["source_ids"]:
            source = sources.get(source_id)
            if (source is None or source.get("read") is not True
                    or classify(source)["role"] not in {"REFERENCE", "REVIEW_TARGET"}):
                issue("unread_or_ineligible_source", source_id)
                continue
            link = source.get("url")
            locator = source["locator"]
            if not (actual_link(row, link) if filled(link)
                    else has_all(row, [locator])):
                issue("evidence_locator_missing", source_id)

    next_steps = blocks.get("次にお願いすること", [])
    for identifier, check in checks.items():
        needed = [check["owner"], check["target"], check["action"]]
        if not any(has_all(line, needed) for line in next_steps):
            issue("required_check_missing", identifier)

    if control.get("calculation") not in (None, "not_needed", "executed", "uncomputed"):
        raise ValueError("Unknown calculation status")
    if control.get("calculation") in ("executed", "uncomputed"):
        tokens = control.get("calculation_tokens", [])
        method = blocks.get("対応した内容・計算方法", [])
        if control["calculation"] == "uncomputed":
            tokens = ["未計算", *tokens]
        if len(tokens) < 3 or not has_all(" ".join(method), tokens):
            issue("calculation_trace_missing")

    arithmetic_results = []
    fixed_scope = "not_run"
    approval_kinds = []
    invoice_status = None
    if work_report:
        if not blocks.get("結論"):
            issue("required_section_missing", "結論")
        verify_numbers(control, blocks, issue, has_all, actual_link)
        check_conclusion_numbers(control, blocks, issue)
        arithmetic_results = arithmetic.audit(control, blocks, issue)
        outcome_check.check(control, blocks, issue)
    if submission is not None:
        fixed_scope = fixed_checks.review(
            control, submission, sources, checks, blocks, issue)
        check_requirements_mandatory(submission, issue)
        approval_kinds = check_approvals(submission, rules, issue)
        invoice_status = check_invoice_record(control, blocks, issue)
        check_submission(submission, blocks, headings, issue, has_all, index)
        check_intake_records(submission, control, claims, blocks, issue, index)
        action_rows = sections(markdown, keep_rows=True).get("次にお願いすること", [])
        check_handoff_rows(checks, action_rows, issue, has_all)
        check_authority(action_rows, checks, submission, sources, has_all, issue)
        check_repeated_explanation(blocks, issue)
        if NOTICE in markdown:
            issue("draft_notice_on_submission")

    status = "needs_review" if issues else "structural_checks_passed"
    formal = submission is not None
    result = {
        "status": status,
        "issues": issues,
        "check_scope": "submission_formal" if formal else "work_report_only_not_formal",
        "formal_submission_check": formal,
        "submission_checks_passed": bool(formal and not issues),
        "rules_sha256": rules_digest,
        "fixed_scope": fixed_scope,
        "invoice_check_status": invoice_status,
        "approval_kinds": approval_kinds,
        "approval_identity_verified": False,
        "external_operation_authorized": False,
        "recalculation_results": arithmetic_results,
        "decision_count": len(claims),
        "required_check_count": len(checks),
        "checks": "請求照合報告の構造・根拠記録・数値登録・固定確認・承認記録の対応",
        "claim_truth_verified": False,
    }
    if not formal:
        result["notice"] = ("正式な提出検査ではありません。"
                            "--submission を付けた検査だけが正式検査です。")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="請求照合報告を検査します。正式検査は --submission 付きの実行です。")
    parser.add_argument("control", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--work-report", action="store_true",
                        help="構造・数値登録の確認のみ。正式な提出検査ではない。")
    parser.add_argument("--submission", type=Path,
                        help="着手時の依頼記録を指定する正式な提出検査。--work-report を含む。")
    audience = parser.add_mutually_exclusive_group()
    audience.add_argument("--technical-details", action="store_true",
                          help="利用者が技術補足を明示的に求めた場合のみ。")
    audience.add_argument("--display-only", action="store_true",
                          help="利用者向け本文の内部用語だけを点検する。")
    audience.add_argument("--audit-draft", action="store_true",
                          help="未検査下書きの表示を点検する。提出可否は判定しない。")
    args = parser.parse_args(argv)
    try:
        control = json.loads(args.control.read_text(encoding="utf-8-sig"))
        markdown = args.report.read_bytes().decode("utf-8-sig")
        if args.audit_draft:
            if args.work_report or args.submission:
                raise ValueError("Draft notice audit requires a separate run")
            if not isinstance(control, dict):
                raise ValueError("control must be an object")
            issues = (display_issues(control, markdown)
                      + draft_notice_issues(markdown, sections(markdown)))
            result = {"status": "needs_review" if issues else "draft_notice_checked",
                      "issues": issues, "check_scope": "audit_draft",
                      "formal_submission_check": False,
                      "submission_checks_passed": False,
                      "notice": "下書き表示の点検であり、正式な提出検査ではありません。"}
        elif args.display_only:
            if args.work_report or args.submission:
                raise ValueError("Report checks cannot be combined with --display-only")
            if not isinstance(control, dict):
                raise ValueError("control must be an object")
            issues = display_issues(control, markdown)
            result = {"status": "needs_review" if issues else "structural_checks_passed",
                      "issues": issues, "check_scope": "display_only",
                      "formal_submission_check": False,
                      "submission_checks_passed": False,
                      "notice": "表示の点検であり、正式な提出検査ではありません。"}
        else:
            request = None
            if args.submission:
                request = json.loads(args.submission.read_text(encoding="utf-8-sig"))
                if not isinstance(request, dict):
                    raise ValueError("A request record is required")
            result = verify(control, markdown,
                            technical_details=args.technical_details,
                            work_report=args.work_report, submission=request)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result = {"status": "invalid_input", "detail": str(error),
                  "check_scope": "submission_formal" if args.submission else "not_formal",
                  "formal_submission_check": bool(args.submission),
                  "submission_checks_passed": False}
    sys.stdout.buffer.write(
        (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return {"draft_notice_checked": 0, "structural_checks_passed": 0,
            "needs_review": 1, "invalid_input": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
