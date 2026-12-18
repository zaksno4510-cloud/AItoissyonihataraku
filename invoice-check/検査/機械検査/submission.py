"""Validate the five report sections and the work list prepared at intake."""
import re
from check_evidence import normalized, operating_statement, source_supports_operation
from material_roles import classify

ORDER = ("結論", "AIの判断", "対応した内容", "AIが間違いやすいところ", "次にお願いすること")
PLACEHOLDER = re.compile(r"^(?:[-ー―…・＊*_.。?？\s]+|TBD|TODO|記入してください|ここに記入|省略|未記入|同上|なし|該当なし)[。！]*$", re.I)


def check_submission(request, blocks, heading_names, issue, has_all, index):
    sections = [name.replace("対応した内容・計算方法", "対応した内容") for name in heading_names]
    standard = [name for name in sections if name in ORDER]
    if standard != list(ORDER):
        issue("report_order_or_count_wrong")
    for name in ORDER:
        entries = list(blocks.get(name, []))
        if name == "対応した内容":
            entries.extend(blocks.get("対応した内容・計算方法", []))
        if not any(not PLACEHOLDER.fullmatch(line.strip()) for line in entries):
            issue("section_empty_or_placeholder", name)

    if not isinstance(request, dict):
        raise ValueError("Expected an intake record")
    items = index(request["items"])
    if not items:
        issue("intake_items_missing")
    for key, item in items.items():
        tokens = item["anchors"]
        if not isinstance(tokens, list) or not tokens or any(not isinstance(s, str) or not s.strip() for s in tokens):
            raise ValueError("Enter nonempty anchors for each request item")
        name = item["section"]
        if name not in {*ORDER, "対応した内容・計算方法", "技術面の確認", "出典"}:
            raise ValueError("Unrecognized report section")
        lines = list(blocks.get(name, []))
        if name == "対応した内容":
            lines.extend(blocks.get("対応した内容・計算方法", []))
        if not any(has_all(re.sub(r"\]\([^)]*\)", "]", line), tokens) for line in lines):
            issue("request_item_missing", key)


NOTICE = "下書き（出力検査は未実施）"


def draft_notice_issues(markdown, blocks):
    """Audit one saved draft without treating the audit as a submission check."""
    conclusion = blocks.get("結論", [])
    if not conclusion or markdown.count(NOTICE) != 1:
        return [{"code": "draft_notice_count"}]
    end = conclusion[-1].rstrip(" *\t")
    if not end.endswith(NOTICE) or not "".join(conclusion).replace(NOTICE, "").strip(" *\t"):
        return [{"code": "draft_notice_location"}]
    return []


def check_intake_records(request, control, claims, blocks, issue, index):
    """Cross-check identifiers recorded before drafting against actual output records."""
    referenced = set()
    for claim in claims.values():
        if claim.get("basis") == "sources" and isinstance(claim.get("source_ids"), list):
            referenced.update(claim["source_ids"])
    numbers = index(control.get("number_records", []))
    checks = index(control["required_checks"])
    calculated = {key for key, row in numbers.items() if row.get("status") in ("computed", "uncomputed")}
    for field, actual in (("required_calculations", calculated), ("required_sources", referenced),
                          ("required_checks", checks)):
        expected = request.get(field, [])
        if not isinstance(expected, list) or any(not isinstance(key, str) or not key.strip() for key in expected):
            raise ValueError(f"{field} must contain nonempty record IDs")
        for key in expected:
            if key not in actual:
                issue("intake_record_missing", f"{field}/{key}")
    if blocks.get("対応した内容・計算方法") and not numbers and control.get("calculation") != "not_needed":
        issue("calculation_record_missing")


def check_handoff_rows(checks, lines, issue, has_all):
    """Use visible source lines. Do not merge adjacent owners into one paragraph."""
    def plain(line):
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        return re.sub(r"^\s*(?:>\s*)?(?:[-+*]\s+|\d+[.)]\s+)?", "", s).replace("**", "").strip()
    rows = [plain(line) for line in lines if line.strip()]
    none = "追加の確認はありません"
    if not checks:
        if rows not in ([none], [none + "。"]):
            issue("no_action_line_required")
        return
    if any(none in line for line in rows):
        issue("actions_contradicted")
    owners = {}
    for key, check in checks.items():
        owner = check["owner"]
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Each check needs an owner")
        owners.setdefault(re.sub(r"\s+", "", owner), []).append((key, check))
    used = {}
    for owner, group in owners.items():
        matching = []
        for pos, row in enumerate(rows):
            if all(has_all(row, [owner, c["target"], c["action"]]) for _, c in group):
                matching.append(pos)
        if len(matching) != 1:
            issue("owner_needs_single_row", group[0][0])
            continue
        pos = matching[0]
        if pos in used:
            issue("multiple_owners_on_row", group[0][0])
        used[pos] = owner
    if len(rows) != len(owners) or len(used) != len(rows):
        issue("handoff_row_count")


def check_repeated_explanation(blocks, issue):
    """Conservative check for copied prose. Repeated values/URLs are not enough."""
    seen = set()
    for name in (*ORDER, "対応した内容・計算方法"):
        for line in blocks.get(name, []):
            for sentence in re.split(r"[。！？]", line):
                text = re.sub(r"[\s*]+", "", sentence.replace(NOTICE, ""))
                if len(text) < 22 or any(x in text for x in ("http", "＝", "×", "](")):
                    continue
                if text in seen:
                    issue("repeated_explanation", name)
                    return
                seen.add(text)


"""Conservative report checks. No authority is granted by this module."""

# Look only at explicit assignments, not requests to collect approval documents.
DECIDE = re.compile(
    r"(?:承認|決裁|支払)(?:の)?(?:可否|判断)(?:を|について)?(?:確定|決定|判断|決裁)"
    r"|(?:承認|決裁)(?:を)?(?:して|する|せよ|しなさい|願い|を行)"
    r"|(?:支払(?:い)?|送金|振込)(?:の)?(?:を)?(?:実行|確定|実施)"
)
def check_authority(rows, checks, request, sources, has_all, issue):
    """Match one specific high-impact action to a predeclared owner and authority source."""
    for row in rows:
        plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", row)
        plain = re.sub(r"[\s*]+", "", plain)
        for match in DECIDE.finditer(plain):
            owner_prefix=re.sub(r"^(?:[-+・]|\d+[.)])", "", plain)
            if re.match(r"(?:いない|いません|はしない|しない|しません|せず|はいけません|はならない|必要はない|権限はない)",plain[match.end():]):
                continue
            for key, c in checks.items():
                source_id=c.get("authority_source_id")
                if not isinstance(source_id,str):
                    continue
                ref = sources.get(source_id)
                if (owner_prefix.startswith(re.sub(r"\s+","",c["owner"])) and key in request.get("required_checks", []) and
                        has_all(row, [c["owner"],c["target"],c["action"]]) and
                        match[0] in re.sub(r"\s+", "", c["action"]) and
                        ref and ref.get("authority")=="approved" and ref.get("read") is True and
                        classify(ref)["role"]=="REFERENCE" and
                        ref.get("authority_owner")==c["owner"] and
                        ref.get("authority_action")==c["action"]):
                    break
            else:
                issue("action_authority_unverified")
                break

NEGATIVE = re.compile(r"未導入|導入(?:は|を)?(?:していない|されていない|していません|されていません)")
HEDGE = re.compile(r"(?:と(?:は|も)?(?:断定|判断|確認|言え|決め|みな)|かどうか|かは|の可能性|ではな|とは限ら|ではありま|という意味|と断言|と誤)")
EXTRA = re.compile(r"常用化(?:済み|を開始し|した)|通常業務(?:で|に)(?:の)?(?:導入|運用)(?:済み|を開始し|した)")
def negative_statement(text):
    clean=normalized(text).replace("*","")
    return any(not HEDGE.match(clean[m.end():]) for m in NEGATIVE.finditer(clean))

def supports_negative(original, excerpt):
    src=normalized(original)
    frag=normalized(excerpt)
    if not frag or not negative_statement(frag):
        return False
    for m in re.finditer(re.escape(frag),src):
        suffix=re.split(r"[。!?]",src[m.end():],1)[0]
        if negative_statement(frag+suffix):
            return True
    return False

def operation(text):
    raw=normalized(text).replace("*","")
    return bool(operating_statement(text) or any(not HEDGE.match(raw[m.end():]) for m in EXTRA.finditer(raw)))

def supports_positive(original,excerpt):
    if source_supports_operation(original,excerpt):
        return True
    src=normalized(original)
    frag=normalized(excerpt)
    if not frag or not EXTRA.search(frag):
        return False
    for m in re.finditer(re.escape(frag),src):
        suffix=re.split(r"[。!?]",src[m.end():],1)[0]
        if any(not HEDGE.match((frag+suffix)[p.end():]) for p in EXTRA.finditer(frag)):
            return True
    return False

def check_stages(blocks,review_rows,review,sources,issue):
    if not isinstance(review,dict):
        return
    support={}
    for key,(row,ids) in review_rows.items():
        finding=review.get("findings",{}).get(key,{})
        if not isinstance(finding,dict) or finding.get("result")!="supported":
            continue
        seen=set()
        for sid in ids:
            passage=finding.get("passages",{}).get(sid,{})
            if not isinstance(passage,dict) or sid not in sources:
                continue
            locator=passage.get("locator","")
            if not isinstance(locator,str) or normalized(locator)!=normalized(sources[sid]["locator"]):
                issue("market_locator_mismatch",sid)
                continue
            src=review.get("source_texts",{}).get(sid,"")
            quote=passage.get("quote","")
            if not all(isinstance(t,str) and t.strip() for t in (src,quote)):
                continue
            if supports_negative(src,quote):
                seen.add("negative")
            if supports_positive(src,quote):
                seen.add("positive")
        for name,test in (("negative",negative_statement),("positive",operation)):
            if test(row) and name in seen:
                support.setdefault(row,set()).add(name)
    for section in ("結論","AIの判断","対応した内容","対応した内容・計算方法","技術面の確認"):
        for row in blocks.get(section,[]):
            for name,test in (("negative",negative_statement),("positive",operation)):
                if not test(row):
                    continue
                if name in support.get(row,set()):
                    continue
                # A conclusion can repeat an already reviewed sentence verbatim.
                if section=="結論" and any(name in kinds and normalized(row) in normalized(source_row)
                                             for source_row,kinds in support.items()):
                    continue
                issue("market_stage_requires_source",section)
