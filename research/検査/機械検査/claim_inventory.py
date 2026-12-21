"""Detect claims and important numbers that were never registered.

The formal submission check used to verify only the decisions, numbers
and checks that were registered in advance, so an unregistered claim or
figure written straight into the conclusion was invisible.  This module
closes that gap for the research pack:

- The intake record (request) must carry the original request text and
  its SHA-256, plus the expected item / decision / number / check ID
  inventories fixed before drafting.  Missing or mismatched inventories
  fail the check; they are never silently treated as empty.
- Every sentence in the conclusion must be covered by a registered
  decision (all of its anchors appear in the sentence), or be a pure
  hold / unverified status sentence without an important number.
- Every entry in the judgment section must be covered by a registered
  decision.
- Every important number in the conclusion or judgment section must be
  registered in number_records (or appear in the original request text
  / expected item anchors).  Money units are canonicalised to yen, so
  120億円 and 12,000,000,000円 are the same registered value.

This detects unregistered text; it does not prove a registered claim
is true.  Source truth is checked against the originals separately.
"""
import hashlib
import re
from decimal import Decimal, InvalidOperation
from unicodedata import normalize

LINK = re.compile(r"\[([^\]\n]+)\]\([^)\n]*\)")
DATE = re.compile(
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日|\d{1,2}月\d{1,2}日"
    r"|\d{1,2}:\d{2}(?::\d{2})?")
NUM = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
UNITS = ("兆円", "億円", "万円", "千円", "円", "ドル", "USD", "JPY", "%",
         "倍", "割", "ポイント", "件", "人", "名", "社", "店舗", "台",
         "本", "冊", "個", "点", "回", "kg", "km", "トン", "億", "万")
TOKEN = re.compile(rf"(?<![\d,.])({NUM})\s*({'|'.join(UNITS)})?(?![\dA-Za-z])")
MONEY_SCALE = {"兆円": Decimal(10) ** 12, "億円": Decimal(10) ** 8,
               "万円": Decimal(10) ** 4, "千円": Decimal(10) ** 3, "円": Decimal(1)}
STATUS_WORDS = ("未確認", "保留", "確認待ち", "止め", "判断できません", "断定できません")


def _canonical(number_text, unit):
    try:
        value = Decimal(number_text.replace(",", ""))
    except InvalidOperation:
        return None
    if unit in MONEY_SCALE:
        return ("円", value * MONEY_SCALE[unit])
    if unit == "億":
        return ("億", value)
    if unit == "万":
        return ("万", value)
    return (unit or "", value)


def important_numbers(text):
    """Return {canonical_key: display_token} for important numbers."""
    cleaned = DATE.sub(" ", normalize("NFKC", LINK.sub(r"\1", text or "")))
    found = {}
    for match in TOKEN.finditer(cleaned):
        number_text, unit = match.group(1), match.group(2)
        plain = number_text.replace(",", "").lstrip("+-")
        if not unit:
            # Plain numbers count when they are large; years do not.
            try:
                value = Decimal(plain)
            except InvalidOperation:
                continue
            following = cleaned[match.end():match.end() + 1]
            if value < 1000 or (1900 <= value <= 2099 and following in "年月日-/"):
                continue
        key = _canonical(number_text, unit)
        if key is not None:
            found.setdefault(key, (number_text + (unit or "")).replace(" ", ""))
    return found


def _ids(rows):
    if not isinstance(rows, list):
        return None
    ids = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
            return None
        ids.append(row["id"])
    return ids


def check_claim_inventory(request, control, blocks, issue, has_all):
    """Cross-check the fixed intake inventories against the report.

    With request=None (structural --work-report comparison) only the
    claim/number coverage against registered records runs; the intake
    inventory checks need the formal submission record.
    """
    if request is not None and not isinstance(request, dict):
        raise ValueError("Expected an intake record")

    request_text = request.get("request_text") if request else ""
    if request and (not isinstance(request_text, str) or not request_text.strip()):
        issue("request_text_missing")
        request_text = ""
    elif request:
        digest = hashlib.sha256(request_text.encode("utf-8")).hexdigest()
        if request.get("request_sha256") != digest:
            issue("request_text_hash_mismatch")

    inventories = () if not request else (
        ("expected_item_ids", _ids(request.get("items"))),
        ("expected_decision_ids", _ids(control.get("decisions"))),
        ("expected_number_ids", _ids(control.get("number_records"))),
        ("expected_check_ids", _ids(control.get("required_checks"))),
    )
    for field, actual in inventories:
        expected = request.get(field)
        if not isinstance(expected, list) or any(
                not isinstance(x, str) or not x.strip() for x in expected):
            issue("expected_inventory_missing", field)
        elif actual is None or list(expected) != actual:
            issue("expected_inventory_mismatch", field)

    decisions = [d for d in control.get("decisions", []) if isinstance(d, dict)]
    anchor_sets = [d["anchors"] for d in decisions
                   if isinstance(d.get("anchors"), list) and d["anchors"]
                   and all(isinstance(a, str) and a.strip() for a in d["anchors"])]

    def covered(text):
        return any(has_all(text, anchors) for anchors in anchor_sets)

    for entry in blocks.get("結論", []):
        for sentence in re.split(r"[。！？!?]", entry):
            sentence = re.sub(r"^\s*(?:[-+*]\s+|\d+[.)]\s+)", "", sentence).strip(" *")
            if not sentence:
                continue
            if covered(sentence):
                continue
            if (any(word in sentence for word in STATUS_WORDS)
                    and not important_numbers(sentence)):
                continue
            issue("unregistered_claim_in_conclusion", sentence[:60])

    for entry in blocks.get("AIの判断", []):
        if entry.strip() and not covered(entry):
            issue("unregistered_claim_in_judgment", entry.strip()[:60])

    registered = {}
    for record in control.get("number_records") or []:
        if isinstance(record, dict) and isinstance(record.get("result"), str):
            registered.update(important_numbers(record["result"]))
    registered.update(important_numbers(request_text))
    for item in (request.get("items") or []) if request else []:
        if isinstance(item, dict) and isinstance(item.get("anchors"), list):
            for anchor in item["anchors"]:
                if isinstance(anchor, str):
                    registered.update(important_numbers(anchor))

    seen = set()
    for section in ("結論", "AIの判断"):
        for entry in blocks.get(section, []):
            for key, display in important_numbers(entry).items():
                if key not in registered and key not in seen:
                    seen.add(key)
                    issue("unregistered_number", display)
