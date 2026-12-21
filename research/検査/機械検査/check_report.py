
"""Check the visible report against the prepared claim, source and review records."""
import argparse
import json
from pathlib import Path
import re
import sys
from unicodedata import normalize
from urllib.parse import urlsplit

from material_roles import classify, filled
from check_evidence import verify_market_evidence
from report_numbers import verify_numbers
from submission import check_authority, check_stages, check_handoff_rows, check_repeated_explanation
import fixed_checks, arithmetic, outcome_check, company_consistency
from claim_inventory import check_claim_inventory
from submission import NOTICE, check_submission, draft_notice_issues, check_intake_records

SECTION=re.compile(r"^\s*(?:>\s*)?(?:#{1,6}\s*)?\*\*(結論|技術面の確認|AIの判断(?:と根拠)?|対応した内容(?:・計算方法)?|AIが間違いやすいところ|次にお願いすること|出典)\*\*(.*)$")
PLAIN_SECTION=re.compile(r"^\s*#{1,6}\s+(結論|技術面の確認|AIの判断(?:と根拠)?|対応した内容(?:・計算方法)?|AIが間違いやすいところ|次にお願いすること|出典)\s*$")
LINK=re.compile(r"\[([^\]\n]+)\]\(\s*(?:<([^>\n]+)>|([^\s)\n]+))\s*\)")


def sections(markdown, heading_names=None, *, keep_rows=False):
    # Exclude hidden comments and code examples from visible evidence.
    text=re.sub(r"<!--[\s\S]*?-->|^[ \t]*(?:\x60{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*(?:\x60{3,}|~{3,})[^\n]*(?:\n|$)","",markdown,flags=re.M)
    result={}
    active=None
    for line in text.splitlines():
        heading=SECTION.match(line) or PLAIN_SECTION.match(line)
        if heading:
            active=heading.group(1).replace("AIの判断と根拠","AIの判断")
            if heading_names is not None:
                heading_names.append(active)
            result.setdefault(active,[]).append(heading.group(2).strip() if heading.lastindex==2 else "")
        elif active and re.match(r"^\s*(?:>\s*)?#{1,6}\s+",line):
            active=None
        elif active:
            result[active].append(line)
    return {name:([x for x in lines if x.strip()] if keep_rows else visible_entries(lines))
            for name,lines in result.items()}


def visible_entries(lines):
    entries=[]
    paragraph=[]
    for line in [*lines,""]:
        boundary = not line.strip() or re.match(r"^\s*(?:>\s*)?(?:[-+*]\s+|\d+[.)]\s+|\|)",line)
        if boundary and paragraph:
            entries.append(" ".join(paragraph))
            paragraph=[]
        if line.strip():
            paragraph.append(line.strip())
    return entries


def compact(value):
    return re.sub(r"[\s*]+","",value)


def has_all(line,tokens):
    return all(filled(token) and compact(token) in compact(line) for token in tokens)


def actual_link(text, expected):
    return any((angle or bare)==expected for _,angle,bare in LINK.findall(text))


def citation_url(line,expected):
    # Reject a mismatched link even if its label contains the expected URL.
    if actual_link(line,expected):
        return True
    text=LINK.sub("",line)
    for match in re.finditer(re.escape(expected),text):
        before=text[:match.start()]
        after=text[match.end():]
        if (not before or before[-1] in " \t　／：:（(<「") and (
                not after or after[0] in " \t　／、。）」)>"):
            return True
    return False


def http(value):
    if not filled(value):
        return False
    parsed=urlsplit(value)
    return parsed.scheme in ("https","http") and bool(parsed.hostname)


def index(rows):
    if not isinstance(rows,list):
        raise ValueError("Expected a list")
    result={}
    for record in rows:
        key=record.get("id")
        if not filled(key) or key in result:
            raise ValueError("Every record must have a distinct id")
        result[key]=record
    return result


# These names belong to the packaged tools and their machine-readable results.
INTERNAL_REPORT_TEXT = re.compile(
    r"(?<![A-Za-z0-9_])(?:recalc_[a-z_]+|summary_amount_conflict|comparison_text_conflict|outcome_conflicts_with_hold|arithmetic\.py|outcome_check\.py|company_(?:consistency|drift|manifest|unverified|manual_conflict|pair_id|review_required|binding_missing)(?:\.py|\.json)?|pair_matches|pair_id|round_places|summary_labels|recalculation_results|fixed_[a-z_]+(?:\.py)?|task_check_rules(?:\.json)?|root_id|SOURCE_OWNER|MISSING_OR_UNKNOWN|TOTAL_SCOPE|DATE_AND_VERSION|IDENTITY_KEYS|INDEPENDENT_SOURCE|OUTSIDE_RECORDS|CUMULATIVE_TOTAL|PREVIOUS_EXECUTION|APPROVAL_CHANGES|RECIPIENT_AND_PROMISE|PAIR_MATCH|CARD_EVIDENCE|check_(?:report|evidence|plan|handoff)\.py|deadline_guard\.py|"
    r"check_(?:management|change_impact|delivery_progress)\.py|execution_updates|delivery_review|criteria_sha256|downstream_to_review|candidate_conflicts(?:\.py)?|needs_resource_assignment|consultation_questions|intake_profile_schema|overdue_unconfirmed|finish_unconfirmed|acceptance_pending|criteria_pending|management_(?:check|review|needs_review)|material_roles\.py|report_numbers\.py|check_requirements\.py|requirements_review|requirements_check|requirements_(?:pending|changed|on_hold|dependency_pending)|number_inventory_missing|number_records|number_trace_missing|"
    r"deadline_check|deadline_control|allows_draft|revocation_notices|authorized_approvers|"
    r"deadline_(?:change|control|scope|elapsed|unchanged|case_version|approver|for_version)[a-z_]*|"
    r"action_authority_unverified|actions_contradicted|calculation_record_missing|calculation_trace_missing|check_purpose\.py|decision_anchor_missing|decision_evidence_missing|decision_inventory_missing|decision_missing_or_ambiguous|draft_notice_checked|draft_notice_on_submission|evidence_locator_missing|handoff_row_count|intake_items_missing|intake_record_missing|internal_inspection_details_visible|market_claim_not_supported|market_claim_review_missing|market_evidence_passage_mismatch|market_evidence_passage_missing|market_evidence_review_missing|market_evidence_review_stale|market_locator_mismatch|market_operating_stage_unsupported|market_report_not_supported|market_source_metadata_missing|market_source_not_displayed|market_source_status_missing|market_sources_section_missing|market_stage_requires_source|multiple_owners_on_row|no_action_line_required|number_inventory_conflicts_with_calculation|number_inventory_missing|number_record_incomplete|number_trace_missing|owner_needs_single_row|repeated_explanation|report_order_or_count_wrong|request_item_missing|required_check_missing|required_section_missing|required_technical_inventory_missing|section_empty_or_placeholder|submission\.py|task_basis_not_visible|unread_or_ineligible_source|unverified_not_visible|verify_catalog\.py|"
    r"recorded_deadline_unverified|needs_review|draft_ready|draft_plan|claim_inventory\.py|structural_only_not_submission|display_only_checked_not_submission|unregistered_(?:number|claim)[a-z_]*|expected_inventory_[a-z_]+|purpose_confirmation_required|request_text_[a-z_]+|company_check_not_in_scope|not_in_scope_standalone|approval_record_digest_matches|approval_identity_verified|rules_manifest_matches|"
    r"work_scope_[a-z_]+|case_confirmation_pending|work_scope\\.py|draft_notice_[a-z_]+|intake_record_missing|calculation_record_missing|submission_checks_passed|structural_checks_passed|market_review_checks_passed|invalid_input|"
    r"market_(?:plan|comparison|row|series|scope|span|chart|conditions|output|period|month|year|base|original|point|answer|direction|rate|evidence|operating|claim|report|source)[a-z_]+|"
    r"evidence_locator_missing|required_check_missing|required_technical_inventory_missing|technical_review_required|"
    r"PROCEED_DRAFT|ROLE_UNRESOLVED|CURRENT_OUTPUT|REVIEW_TARGET|WORK_CONTEXT|"
    r"SIMULATION_ONLY_NO_GO|ADVISORY_ONLY_SIMULATION_ONLY|human_only|"
    r"human_(?:clarification_required|execution_approval_required|approval_required))"
    r"(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_-])--(?:audit-draft|submission|work-report|require-deadline-control|require-requirements-review|evidence-review|technical-details|company-dir|display-only)(?![A-Za-z0-9_])"
    r'|"(?:findings|revocation_notices|deadline_check|claim_truth_verified)"\s*:'
    r"|(?:終了コード|exit code)\s*[:：=]?\s*[012]\b",
    re.IGNORECASE,
)
RESEARCH_REFERENCE = re.compile(
    r"(?<![A-Za-z0-9_])(?:BHV-\d+|RSM-\d+|BND\d+-\d+-M\d+)(?![A-Za-z0-9_])", re.IGNORECASE
)
TASK_REFERENCE = re.compile(r"(?<![A-Za-z0-9_])(AT\-N01|AT\-N02|AT\-N03|AT\-N04|AT\-P01|AT\-P02|AT\-R01|AT\-R02|AT\-R03|AT\-R04|AW\-N01|AW\-N02|AW\-N03|AW\-N04|AW\-P01|AW\-P02|AW\-R01|AW\-R02|AW\-R03|AW\-R04|CS\-N01|CS\-N02|CS\-N03|CS\-N04|CS\-N05|CS\-N06|CS\-P01|CS\-P02|CS\-P03|CS\-P04|CS\-R01|CS\-R02|CS\-R03|CS\-R04|CS\-R05|GN\-N01|GN\-N02|GN\-N03|GN\-N04|GN\-A01|GN\-A02|GN\-A03|GN\-A04|GN\-B01|GN\-B02|GN\-B03|GN\-B04|GN\-B05|IN\-N01|IN\-N02|IN\-N03|IN\-N04|IN\-R01|IN\-R02|IN\-R03|IN\-R04|ED\-N01|ED\-N02|ED\-N03|ED\-N04|ED\-N05|ED\-P01|ED\-P02|ED\-R01|ED\-R02|TR\-N01|TR\-N02|TR\-N03|TR\-N04|TR\-P01|TR\-P02|TR\-R01|TR\-R02|RT\-N01|RT\-N02|RT\-N03|RT\-P01|RT\-P02|RT\-P03|RT\-R01|RT\-R02|PB\-N01|PB\-N02|PB\-N03|PB\-P01|PB\-P02|PB\-R01|PB\-R02|RC\-N01|RC\-N02|RC\-N03|RC\-N04|RC\-P01|RC\-P02|RC\-R01|RC\-R02|RC\-R03|RC\-R04|TD\-N01|TD\-N02|TD\-N03|TD\-N04|TD\-N05|TD\-N06|TD\-P01|TD\-P02|TD\-P03|TD\-R01|TD\-R02|TD\-R03|TD\-R04|TD\-R05)(?![A-Za-z0-9_])",re.IGNORECASE)
CARD_REFERENCE = re.compile(
    r"(?<![A-Za-z0-9_])((?:(?:AT|AW|CS|G|IN|PUB|RC|TD)-W|(?:C|F|M|MF|SAL)-H|(?:MR|OH|TM)-)[0-9]{2})"
    r"(?![A-Za-z0-9_])", re.IGNORECASE,
)
CONTEXTUAL_INTERNAL_LABEL = re.compile(
    r"(?:判定(?:結果)?|状態|処理区分|資料用途)\s*(?:は|[:：=])?\s*[*\x60]*(?:HOLD|ASK|REFERENCE)(?![A-Za-z0-9_])"
    r"|[\x60](?:HOLD|ASK|REFERENCE)[\x60]"
    r"|^\s*(?:[-*>#]\s*)*(?:HOLD|ASK|REFERENCE)\s*$"
)
SHORT_MATERIAL_REFERENCE = re.compile(r"(?<![A-Za-z0-9_])(M-?0[0-9]{1,2})(?![A-Za-z0-9_])", re.IGNORECASE)
LABELED_MATERIAL_REFERENCE = re.compile(
    r"(?:資料(?:番号|ID)?|案件(?:番号|ID)?)\s*[:：]?\s*(M-?[0-9]{1,3})(?![A-Za-z0-9_])", re.IGNORECASE
)


def internal_report_lines(markdown, user_reference_ids):
    # Keep link labels and code blocks since both appear in the report.
    text = re.sub(r"<!--[\s\S]*?-->", lambda match: "\n" * match[0].count("\n"), markdown)
    for number, line in enumerate(text.splitlines(), 1):
        visible = normalize("NFKC", LINK.sub(r"\1", line))
        if (INTERNAL_REPORT_TEXT.search(visible) or RESEARCH_REFERENCE.search(visible)
                or CONTEXTUAL_INTERNAL_LABEL.search(visible)):
            yield number
        elif any(
            match[1].upper() not in user_reference_ids
            for pattern in (TASK_REFERENCE, CARD_REFERENCE, SHORT_MATERIAL_REFERENCE, LABELED_MATERIAL_REFERENCE)
            for match in pattern.finditer(visible)
        ):
            yield number


def display_issues(control, markdown):
    references = control.get("user_reference_ids", [])
    if not isinstance(references, list) or not all(isinstance(value, str) for value in references):
        raise ValueError("user_reference_ids must be a list of strings")
    reference_ids = {normalize("NFKC", value).strip().upper() for value in references}
    return [
        {"code": "internal_inspection_details_visible", "id": f"line {number}"}
        for number in internal_report_lines(markdown, reference_ids)
    ]


def verify(control, markdown, *, evidence_review=None, report_bytes=None, technical_details=False, work_report=False, submission=None, company_dir=None):
    headings = []
    blocks=sections(markdown, headings)
    if submission is not None:
        work_report = True
    issues=[] if technical_details else display_issues(control,markdown)
    def issue(code,identifier=None):
        issues.append({"code":code,**({"id":identifier} if identifier else {})})

    sources=index(control["sources"])
    claims=index(control["decisions"])
    checks=index(control["required_checks"])
    if not filled(control.get("card_id")):
        raise ValueError("card_id is required")
    for key in ("AIの判断","AIが間違いやすいところ"):
        if not any(filled(line) for line in blocks.get(key,[])):
            issue("required_section_missing",key)
    if not claims:
        issue("decision_inventory_missing")

    technical_required = control.get("technical_review_required", False)
    if not isinstance(technical_required, bool):
        raise ValueError("technical_review_required must be a boolean")
    technical_claims = [claim for claim in claims.values() if claim.get("section") == "技術面の確認"]
    if technical_required and not technical_claims:
        issue("required_technical_inventory_missing")
    if (technical_required or technical_claims) and not blocks.get("技術面の確認"):
        issue("required_section_missing", "技術面の確認")

    market=control["card_id"]=="MR-01"
    review_rows={}
    decisions=blocks.get("AIの判断",[])
    citations=blocks.get("出典",[])
    if market and not citations:
        issue("market_sources_section_missing")
    for identifier,claim in claims.items():
        anchors=claim["anchors"]
        if not isinstance(anchors,list) or not anchors:
            issue("decision_anchor_missing",identifier)
            continue
        if claim.get("section","AIの判断")=="AIの判断":
            body=decisions
        elif market and claim["section"]=="結論":
            body=blocks.get("結論",[])
        elif claim["section"]=="対応した内容":
            body=blocks.get("対応した内容",[])+blocks.get("対応した内容・計算方法",[])
        elif claim["section"]=="技術面の確認":
            body=blocks.get("技術面の確認",[])
        else:
            raise ValueError("Unsupported decision section")
        related=[line for line in body if has_all(line,anchors)]
        if len(related)!=1:
            issue("decision_missing_or_ambiguous",identifier)
            continue
        row=related[0]
        state=claim["basis"]
        if state=="unverified":
            if "未確認" not in row:
                issue("unverified_not_visible",identifier)
            continue
        if state=="task_only" and not market:
            if not filled(claim.get("task_description")) or not has_all(row,[claim["task_description"]]):
                issue("task_basis_not_visible",identifier)
            continue
        if state!="sources" or not isinstance(claim.get("source_ids"),list) or not claim["source_ids"]:
            issue("decision_evidence_missing",identifier)
            continue
        review_rows[identifier]=(row, claim["source_ids"])
        for source_id in claim["source_ids"]:
            source=sources.get(source_id)
            if source is None or source.get("read") is not True or classify(source)["role"] not in {"REFERENCE","REVIEW_TARGET"}:
                issue("unread_or_ineligible_source",source_id)
                continue
            link=source.get("url")
            locator=source["locator"]
            if not ((citation_url(row,link) if market else actual_link(row,link)) if filled(link) else has_all(row,[locator])):
                issue("evidence_locator_missing",source_id)
            if market:
                names=("publisher","document","publication_or_revision","target_period","retrieved_at")
                if not http(link) or not all(filled(source.get(n)) for n in names):
                    issue("market_source_metadata_missing",source_id)
                elif not any(citation_url(c,link) and has_all(c,[source[n] for n in names]) for c in citations):
                    issue("market_source_not_displayed",source_id)

    if market and not any(c["basis"]=="sources" for c in claims.values()) and not any("未確認" in line for line in citations):
        issue("market_source_status_missing")
    next_steps=blocks.get("次にお願いすること",[])
    for identifier,check in checks.items():
        needed=[check["owner"],check["target"],check["action"]]
        if not any(has_all(line,needed) for line in next_steps):
            issue("required_check_missing",identifier)

    if control.get("calculation") not in (None,"not_needed","executed","uncomputed"):
        raise ValueError("Unknown calculation status")
    if control.get("calculation") in ("executed","uncomputed"):
        tokens=control.get("calculation_tokens",[])
        method=blocks.get("対応した内容・計算方法",[])
        if control["calculation"]=="uncomputed":
            tokens=["未計算",*tokens]
        if len(tokens)<3 or not has_all(" ".join(method),tokens):
            issue("calculation_trace_missing")
    arithmetic_results=[]
    company=None
    if work_report:
        if not blocks.get("結論"):
            issue("required_section_missing", "結論")
        verify_numbers(control, blocks, issue, has_all, actual_link)
        if submission is None:
            check_claim_inventory(None, control, blocks, issue, has_all)
        arithmetic_results=arithmetic.audit(control,blocks,issue)
        outcome_check.check(control,blocks,issue)
    if market:
        import market_guard
        market_guard.audit(submission,control,markdown,sources,evidence_review,issue)
        verify_market_evidence(
            report_bytes if report_bytes is not None else markdown.encode("utf-8"),
            review_rows, evidence_review, issue,
        )
        check_stages(blocks,review_rows,evidence_review,sources,issue)
    if submission is not None:
        fixed_scope = fixed_checks.review(control,submission,sources,checks,blocks,issue)
        # Company-manual consistency is out of scope for this standalone
        # pack.  Not asking for it is recorded explicitly; asking for it
        # fails instead of passing unverified.
        if company_dir is not None or submission.get("company_pair_id"):
            company=company_consistency.verify(company_dir,control["card_id"],submission.get("company_pair_id"))
            issue("company_check_not_in_scope")
        else:
            company={"status":"not_in_scope_standalone","usable":False,
                     "guidance":"会社専用手順書の照合はこの単体パックの対象外です。照合済みとして扱いません。"}
        # Purpose confirmation is mandatory for research submissions:
        # omitting purpose_required / the purpose record cannot pass.
        requirements_review=submission.get("requirements_review")
        purpose_review=requirements_review.get("purpose_review") if isinstance(requirements_review,dict) else None
        if (not isinstance(requirements_review,dict)
                or requirements_review.get("purpose_required") is not True
                or not isinstance(purpose_review,dict)
                or purpose_review.get("required") is not True):
            issue("purpose_confirmation_required")
        from work_scope import check_delivery
        check_delivery(submission, issue)
        check_claim_inventory(submission, control, blocks, issue, has_all)
        check_submission(submission, blocks, headings, issue, has_all, index)
        check_intake_records(submission, control, claims, blocks, issue, index)
        action_rows = sections(markdown, keep_rows=True).get("次にお願いすること", [])
        check_handoff_rows(checks, action_rows, issue, has_all)
        check_authority(action_rows,checks,submission,sources,has_all,issue)
        check_repeated_explanation(blocks, issue)
        if NOTICE in markdown:
            issue("draft_notice_on_submission")
    if issues:
        status = "needs_review"
    elif submission is not None:
        status = "market_review_checks_passed" if market else "structural_checks_passed"
    else:
        # --work-report alone (or no flag) is a structural comparison
        # against registered records only.  It is not a formal
        # submission check and must never read as a pass.
        status = "structural_only_not_submission"
    result = {"status":status,"issues":issues,
            "company":company,"recalculation_results":arithmetic_results,
            "fixed_scope":fixed_scope if submission is not None else "not_run","decision_count":len(claims),"required_check_count":len(checks),
            "checks":"出力との対応・出典の記録・確認事項の件数と文面","claim_truth_verified":False,
            "formal_submission_check":submission is not None,
            "submission_checks_passed":bool(submission is not None and not issues)}
    if submission is None:
        result["notice"]="正式な提出検査ではありません。登録済み記録との構造照合のみです。正式提出には --submission 付きで検査してください。"
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("control",type=Path)
    parser.add_argument("report",type=Path)
    parser.add_argument("--company-dir",type=Path)
    parser.add_argument("--evidence-review",type=Path)
    parser.add_argument("--work-report", action="store_true",
                        help="Structural comparison against registered records only. NOT a formal submission check; use --submission for that.")
    parser.add_argument("--submission", type=Path, help="Check all five sections and the request saved before drafting. Includes --work-report.")
    audience=parser.add_mutually_exclusive_group()
    audience.add_argument("--technical-details", action="store_true",
                          help="The user explicitly requested a technical supplement.")
    audience.add_argument("--display-only", action="store_true",
                          help="Check standalone user-facing Markdown for internal terms.")
    audience.add_argument("--audit-draft", action="store_true",
                          help="Review the status notice of one untested draft, without certifying submission.")
    args=parser.parse_args()
    try:
        if args.company_dir is not None and not args.submission:
            raise ValueError("会社用の検査には着手時の依頼記録が必要です。")
        control=json.loads(args.control.read_text(encoding="utf-8-sig"))
        report=args.report.read_bytes()
        markdown=report.decode("utf-8-sig")
        if args.audit_draft:
            if args.evidence_review or args.work_report or args.submission:
                raise ValueError("Draft notice audit requires a separate run")
            issues = display_issues(control, markdown) + draft_notice_issues(markdown, sections(markdown))
            result = {"status": "needs_review" if issues else "draft_notice_checked", "issues": issues,
                      "formal_submission_check": False, "submission_checks_passed": False}
        elif args.display_only:
            if args.evidence_review or args.work_report or args.submission:
                raise ValueError("Report checks cannot be combined with --display-only")
            issues=display_issues(control,markdown)
            result={"status":"needs_review" if issues else "display_only_checked_not_submission","issues":issues,
                      "formal_submission_check":False,"submission_checks_passed":False,
                      "notice":"表示文面の点検のみです。正式な提出検査ではありません。"}
        else:
            review=json.loads(args.evidence_review.read_text(encoding="utf-8-sig")) if args.evidence_review else None
            request = None
            if args.submission:
                request = json.loads(args.submission.read_text(encoding="utf-8-sig"))
                if not isinstance(request, dict):
                    raise ValueError("A request record is required")
            result=verify(
                control, markdown, evidence_review=review, report_bytes=report,
                technical_details=args.technical_details, work_report=args.work_report, submission=request, company_dir=args.company_dir,
            )
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as error:
        result={"status":"invalid_input","detail":str(error)}
    result.setdefault("formal_submission_check", bool(args.submission))
    result["submission_checks_passed"] = bool(
        args.submission and result["status"] in {"structural_checks_passed", "market_review_checks_passed"})
    sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,indent=2)+"\n").encode("utf-8"))
    sys.exit({"draft_notice_checked":0,"display_only_checked_not_submission":0,"structural_only_not_submission":0,"structural_checks_passed":0,"market_review_checks_passed":0,"needs_review":1,"invalid_input":2}[result["status"]])

if __name__=="__main__":
    main()

