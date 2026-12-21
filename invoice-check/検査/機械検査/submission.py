"""請求照合報告の提出検査（5項目の順序・依頼記録・引き継ぎ行・権限）。

市場調査など他業務の検査は含まない。権限の検査は、承認・支払いなどの
高影響操作を人へ依頼する文が、着手時に登録された担当・権限記録と
対応しているかを見るだけで、操作の許可を与えるものではない。
"""
import re

from material_roles import classify

ORDER = ("結論", "AIの判断", "対応した内容", "AIが間違いやすいところ", "次にお願いすること")
PLACEHOLDER = re.compile(
    r"^(?:[-ー―…・＊*_.。?？\s]+|TBD|TODO|記入してください|ここに記入|省略|未記入|同上|なし|該当なし)[。！]*$",
    re.I)
NOTICE = "下書き（出力検査は未実施）"


def check_submission(request, blocks, heading_names, issue, has_all, index):
    sections = [name.replace("対応した内容・計算方法", "対応した内容")
                for name in heading_names]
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
        if (not isinstance(tokens, list) or not tokens
                or any(not isinstance(s, str) or not s.strip() for s in tokens)):
            raise ValueError("Enter nonempty anchors for each request item")
        name = item["section"]
        if name not in {*ORDER, "対応した内容・計算方法", "技術面の確認", "出典"}:
            raise ValueError("Unrecognized report section")
        lines = list(blocks.get(name, []))
        if name == "対応した内容":
            lines.extend(blocks.get("対応した内容・計算方法", []))
        if not any(has_all(re.sub(r"\]\([^)]*\)", "]", line), tokens) for line in lines):
            issue("request_item_missing", key)


def draft_notice_issues(markdown, blocks):
    """下書き表示の点検。提出可否の判定には使わない。"""
    conclusion = blocks.get("結論", [])
    if not conclusion or markdown.count(NOTICE) != 1:
        return [{"code": "draft_notice_count"}]
    end = conclusion[-1].rstrip(" *\t")
    if not end.endswith(NOTICE) or not "".join(conclusion).replace(NOTICE, "").strip(" *\t"):
        return [{"code": "draft_notice_location"}]
    return []


def check_intake_records(request, control, claims, blocks, issue, index):
    """着手時に控えた識別子一覧と、報告側の記録を突き合わせる。"""
    referenced = set()
    for claim in claims.values():
        if claim.get("basis") == "sources" and isinstance(claim.get("source_ids"), list):
            referenced.update(claim["source_ids"])
    numbers = index(control.get("number_records", []))
    checks = index(control["required_checks"])
    calculated = {key for key, row in numbers.items()
                  if row.get("status") in ("computed", "uncomputed")}
    for field, actual in (("required_calculations", calculated),
                          ("required_sources", referenced),
                          ("required_checks", checks)):
        expected = request.get(field, [])
        if (not isinstance(expected, list)
                or any(not isinstance(key, str) or not key.strip() for key in expected)):
            raise ValueError(f"{field} must contain nonempty record IDs")
        for key in expected:
            if key not in actual:
                issue("intake_record_missing", f"{field}/{key}")
    if (blocks.get("対応した内容・計算方法") and not numbers
            and control.get("calculation") != "not_needed"):
        issue("calculation_record_missing")


def check_handoff_rows(checks, lines, issue, has_all):
    """「次にお願いすること」を担当者ごとの行で照合する。"""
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
        matching = [pos for pos, row in enumerate(rows)
                    if all(has_all(row, [owner, c["target"], c["action"]]) for _, c in group)]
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


# 承認・支払いなどの明示的な依頼だけを見る。承認文書の収集依頼は対象外。
DECIDE = re.compile(
    r"(?:承認|決裁|支払)(?:の)?(?:可否|判断)(?:を|について)?(?:確定|決定|判断|決裁)"
    r"|(?:承認|決裁)(?:を)?(?:して|する|せよ|しなさい|願い|を行)"
    r"|(?:支払(?:い)?|送金|振込)(?:の)?(?:を)?(?:実行|確定|実施)")


def check_authority(rows, checks, request, sources, has_all, issue):
    """高影響操作の依頼が、登録済みの担当と権限記録に対応するかを見る。

    対応していても、この検査が操作を許可するわけではない。
    承認者本人の証明は実行環境側の責任であり、ここでは行わない。
    """
    for row in rows:
        plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", row)
        plain = re.sub(r"[\s*]+", "", plain)
        for match in DECIDE.finditer(plain):
            owner_prefix = re.sub(r"^(?:[-+・]|\d+[.)])", "", plain)
            if re.match(r"(?:いない|いません|はしない|しない|しません|せず|はいけません|はならない|必要はない|権限はない)",
                        plain[match.end():]):
                continue
            for key, c in checks.items():
                source_id = c.get("authority_source_id")
                if not isinstance(source_id, str):
                    continue
                ref = sources.get(source_id)
                if (owner_prefix.startswith(re.sub(r"\s+", "", c["owner"]))
                        and key in request.get("required_checks", [])
                        and has_all(row, [c["owner"], c["target"], c["action"]])
                        and match[0] in re.sub(r"\s+", "", c["action"])
                        and ref and ref.get("authority") == "approved"
                        and ref.get("read") is True
                        and classify(ref)["role"] == "REFERENCE"
                        and ref.get("authority_owner") == c["owner"]
                        and ref.get("authority_action") == c["action"]):
                    break
            else:
                issue("action_authority_unverified")
                break
